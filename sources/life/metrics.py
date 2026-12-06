"""Source-labelled metrics: ratings, heat and audience measures stay distinct."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import re
import requests
from bs4 import BeautifulSoup
from .catalog import clean
from .details import identity
from .drama_details import normalized
from .localization import is_chinese, prefer_chinese
from .netflix import age_hours

NIELSEN = 'https://www.nielsenkorea.co.kr/ratings/'
CN_RATINGS = 'https://piaofang.maoyan.com/tv-viewing'


def number(value):
    try:
        value = float(str(value).replace(',', ''))
        return value if 0 <= value < float('inf') else None
    except (ValueError, TypeError): return None


def parse_nielsen(data):
    if data.get('success') is not True or data.get('market') != '전국' or data.get('target') != 'household' or data.get('variable') != 'rating' or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(data.get('date') or '')):
        raise ValueError('Unexpected Nielsen basis')
    result = []
    for row in (data.get('data') or [])[:50]:
        name = clean(row.get('program')); value = number(row.get('value'))
        if not name or value is None or value > 100 or re.search(r'<재>|재방송', name): continue
        # Keep season suffixes: 굿파트너2 must never match 굿파트너.
        title = re.findall(r'\(([^()]*)\)', name)
        title = title[-1] if title else name
        title = re.sub(r'<[^>]*>', '', title).strip()
        result.append({'name': title, 'network': clean(row.get('channel')), 'value': value, 'dataDate': data['date'],
                       'basis': '全国 · 家庭 · 无线台' if data.get('ch_group') == 1 else '全国 · 家庭 · 综合编成' if data.get('ch_group') == 2 else '全国 · 家庭 · 有线台'})
    if not result: raise ValueError('Empty Nielsen data')
    return result


def parse_cn_ratings(html):
    soup = BeautifulSoup(html, 'html.parser'); result = []
    for row in soup.select('tr.body-row')[:30]:
        name = row.select_one('.video-name'); channel = row.select_one('.web-info'); value = row.select_one('.attention-wrap')
        if not name or not channel or not value: continue
        rating = number(value.get_text())
        if rating is not None and rating <= 100:
            result.append({'name': clean(name.get_text()), 'network': clean(channel.get_text()), 'value': rating, 'basis': '猫眼页面实时收视率快照'})
    if not result: raise ValueError('Empty Maoyan ratings')
    return result


def fetch_audience(region):
    session = requests.Session(); session.headers.update({'User-Agent': 'Mozilla/5.0'})
    if region == 'CN':
        response = session.get(CN_RATINGS, timeout=8); response.raise_for_status(); response.encoding = 'utf-8'
        return parse_cn_ratings(response.text)
    rows = []
    for group in ('1', '2', '3'):
        response = session.get('https://www.nielsenkorea.co.kr/api/ratings.asp', params={'ch_group':group,'tag':'daily','market':'1000','target':'household','variable':'rating','limit':30}, timeout=7)
        response.raise_for_status(); rows.extend(parse_nielsen(response.json()))
    return rows


def collect_audience(previous, *, fetcher=fetch_audience, now=None):
    now = now or datetime.now(timezone.utc); stamp = now.isoformat(timespec='seconds')
    old = previous.get('audience') or {}
    def collect(region):
        cached = old.get(region) or {}; rows = cached.get('entries') or []
        if rows and cached.get('state') == 'fresh' and age_hours(cached.get('updatedAt'), now) < 20: return region, cached
        base = {'sourceLabel': 'Nielsen Korea' if region == 'KR' else '猫眼电视收视', 'sourceUrl': NIELSEN if region == 'KR' else CN_RATINGS}
        try:
            current = fetcher(region)
            if not current: raise ValueError('Empty audience data')
            return region, {**base, 'entries':current[:90], 'state':'fresh', 'updatedAt':stamp, 'attemptedAt':stamp}
        except (requests.RequestException, ValueError, TypeError):
            valid = rows and age_hours(cached.get('updatedAt'),now) < 72
            return region, {**base, **cached, 'entries':rows if valid else [], 'state':'cached' if valid else 'unavailable','attemptedAt':stamp}
    with ThreadPoolExecutor(max_workers=2) as pool: return dict(pool.map(collect, ('CN','KR')))


def metric(kind, label, value, unit, source, url, updated='', date='', basis=''):
    return {'kind':kind,'label':label,'value':value,'unit':unit,'source':source,'sourceUrl':url,'updatedAt':updated,'dataDate':date,'basis':basis}


def rating_metric(item, fallback_date=''):
    value = number(item.get('doubanRate'))
    if not value or value > 10: return []
    ident = identity(item)
    url = item.get('doubanUrl') or item.get('detailUrl') or (f'https://{ident[0]}.douban.com/subject/{ident[1]}/' if ident else '')
    if not re.fullmatch(r'https://(?:movie|book)\.douban\.com/subject/\d+/?', url): return []
    return [metric('douban','豆瓣评分',value,'/10','豆瓣',url,item.get('doubanRatingAt') or item.get('detailUpdatedAt') or fallback_date,basis=f"{item.get('doubanRatingCount')} 人评价" if item.get('doubanRatingCount') else '')]


def imdb_metric(item):
    value=number(item.get('imdbRating'));sid=item.get('imdbId') or ''
    if not value or value>10 or not re.fullmatch(r'tt\d{7,10}',sid):return []
    return [metric('imdb','IMDb 评分',value,'/10','IMDb',f'https://www.imdb.com/title/{sid}/',item.get('imdbRatingAt',''),item.get('imdbDataDate',''),f"全剧/影片评分 · {item.get('imdbVotes',0)} 人评价")]


def attach_metrics(payload):
    status = payload.get('sourceStatus') or {}; schedule = payload.get('tvSchedule') or {}; catalog = schedule.get('catalog') or {}
    lists = {key:rows for key,rows in payload.items() if isinstance(rows,list)}
    for key,rows in lists.items():
        for item in rows:
            rate=number(item.get('rate'))
            if identity(item) and rate and rate<=10:
                item.update({'doubanRate':rate,'doubanRatingCount':item.get('ratingCount') or '', 'doubanRatingAt':(status.get(key) or {}).get('updatedAt','')})
    # A unique, exact identity supplies Chinese fields to other lists without extra requests.
    aliases = {}
    candidates = [*catalog.values(), *(item for rows in lists.values() for item in rows if identity(item))]
    for item in candidates:
        ident = identity(item)
        key = item.get('canonicalId') or (f'douban:{ident[1]}' if ident and ident[0]=='movie' else f'book:{ident[1]}' if ident else item.get('sourceUrl') or item.get('originalName'))
        names = [item.get('name'),item.get('nameZh'),item.get('originalName'),*(item.get('aliases') or [])]
        for name in names:
            if name: aliases.setdefault(normalized(name),{})[key] = item
    for key, rows in lists.items():
        if key.startswith('book') or key == 'bookList': continue
        for item in rows:
            matches = aliases.get(normalized(item.get('name')), {})
            if len(matches) != 1: continue
            match = next(iter(matches.values()))
            if item.get('year') and match.get('year') and str(item['year']) != str(match['year']): continue
            chinese_name = match.get('nameZh') or match.get('name')
            if is_chinese(chinese_name) and not is_chinese(item.get('name')):
                item['originalName'] = item.get('name'); item['name'] = chinese_name
            for field in ('intro','actors','creators','genres'):
                if match.get(field): item[field] = prefer_chinese(item.get(field),match[field])
            for field in ('doubanRate','doubanRatingCount','doubanRatingAt','doubanUrl'):
                if match.get(field): item[field] = match[field]
            ident = identity(match)
            if ident and ident[0] == 'movie': item['doubanUrl'] = f'https://movie.douban.com/subject/{ident[1]}/'

    boxes = {normalized(item.get('name')):item for item in payload.get('boxReal') or []}
    heats = {normalized(item.get('name')):item for item in payload.get('tvList') or [] if item.get('hot') not in (None,'')}
    for key, rows in lists.items():
        for item in rows:
            values = rating_metric(item) + imdb_metric(item)
            if key in ('movieShowing','doubanList','boxReal') and (box := boxes.get(normalized(item.get('name')))):
                info = status.get('boxReal') or {}; source = info.get('sourceLabel') or '票房榜'
                for field,label,unit in [('box','当日票房',box.get('boxUnit') or '万元'),('total','累计票房',box.get('totalUnit'))]:
                    value = number(box.get(field))
                    if value is not None and unit: values.append(metric(field,label,value,unit,source,info.get('sourceUrl',''),info.get('updatedAt',''),box.get('dataDate') or info.get('dataDate','')))
            if key.startswith('tv') and (hot := heats.get(normalized(item.get('name')))):
                info=status.get('tvList') or {}
                values.append(metric('heat','猫眼热度' if hot.get('source')=='maoyan-web-heat' else '艺恩热度',hot['hot'],'',info.get('sourceLabel',''),info.get('sourceUrl',''),info.get('updatedAt',''),basis='网播关注热度，非收视率'))
            item['metrics'] = values

    for key, item in catalog.items():
        for candidate in candidates:
            ident = identity(candidate)
            if ident and ident[0]=='movie' and item.get('canonicalId') == f'douban:{ident[1]}':
                for field in ('intro','actors','creators','genres'):
                    if candidate.get(field): item[field] = prefer_chinese(item.get(field),candidate[field])
                if candidate.get('doubanRate') and str(candidate.get('doubanRatingAt') or '') >= str(item.get('doubanRatingAt') or ''):
                    for field in ('doubanRate','doubanRatingCount','doubanRatingAt'):
                        if candidate.get(field): item[field]=candidate[field]
        values = rating_metric(item) + imdb_metric(item)
        region = item.get('countryCode'); names = [item.get('nameZh'),item.get('originalName'),*(item.get('aliases') or [])]
        names = {normalized(name) for name in names if name}
        networks = {normalized(row.get('network')) for row in schedule.get('entries') or [] if row.get('showKey')==key}
        if region == 'CN' and (hot := next((heats[name] for name in names if name in heats),None)):
            info=status.get('tvList') or {}
            values.append(metric('heat','猫眼热度' if hot.get('source')=='maoyan-web-heat' else '艺恩热度',hot['hot'],'',info.get('sourceLabel',''),info.get('sourceUrl',''),info.get('updatedAt',''),basis='网播关注热度，非收视率'))
        audience=(payload.get('audience') or {}).get(region) or {}
        matches=[]
        for row in audience.get('entries') or []:
            title=normalized(row.get('name'))
            exact = title in names
            # Only strip explicit spacing or multiple episode numbers; a bare 2 may be a sequel.
            if region=='CN': exact = exact or normalized(re.sub(r'(?:\s+\d+(?:\s+\d+)*|\d+\s+\d+(?:\s+\d+)*)\s*$','',row.get('name',''))) in names
            if exact and normalized(row.get('network')) in networks: matches.append(row)
        # Multiple sessions of one programme cannot be silently reduced to a maximum.
        if len(matches)==1:
            row=matches[0]
            values.append(metric('audience','全国家庭收视率' if region=='KR' else '猫眼实时收视率',row['value'],'%',audience.get('sourceLabel',''),audience.get('sourceUrl',''),audience.get('updatedAt',''),row.get('dataDate',''),row.get('basis','')))
        item['metrics']=values
    return payload

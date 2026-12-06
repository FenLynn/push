"""Resolve exact film/series identities with bounded requests and per-title caches."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import re
from time import monotonic
from urllib.parse import quote
import requests
from bs4 import BeautifulSoup
from .details import identity, parse_details
from .drama_details import normalized
from .localization import is_chinese, prefer_chinese
from .netflix import age_hours
from .imdb import collect_imdb


def get_json(url, params=None):
    response=requests.get(url,params=params,headers={'User-Agent':'Mozilla/5.0','Referer':'https://movie.douban.com/'},timeout=6)
    response.raise_for_status(); return response.json()


def base_title(name):
    return re.sub(r':\s*(?:Season\s+\d+.*|Limited Series)\s*$', '', str(name or ''), flags=re.I).strip()


def netflix_metadata(url):
    if not re.fullmatch(r'https://www\.netflix\.com/title/\d+',str(url or '')):return {}
    try:
        with requests.get(url,headers={'User-Agent':'Mozilla/5.0'},timeout=6,stream=True) as response:
            response.raise_for_status();body=bytearray()
            for chunk in response.iter_content(65536):
                body.extend(chunk)
                if len(body)>3_000_000:raise ValueError('Netflix detail exceeded budget')
        soup=BeautifulSoup(bytes(body),'html.parser')
        for script in soup.select('script[type="application/ld+json"]'):
            data=json.loads(script.get_text())
            if data.get('@type') in ('TVSeries','Movie'):
                year=str(data.get('startDate') or data.get('dateCreated') or '')[:4]
                return {'year':year if year.isdigit() else '', 'kind':'tv' if data['@type']=='TVSeries' else 'movie'}
    except (requests.RequestException,ValueError,TypeError):pass
    return {}


def resolve_title(item, kind, *, request=get_json, metadata_fetcher=netflix_metadata):
    original = item.get('originalName') or item.get('nameZh') or item.get('name') or ''
    title = base_title(original); year = str(item.get('year') or '')
    now=datetime.now(timezone.utc)
    metadata=({'year':item['netflixYear'],'kind':item.get('netflixKind')} if item.get('netflixYear') and age_hours(item.get('netflixMetadataAt'),now)<30*24 else metadata_fetcher(item.get('url'))) if item.get('source')=='netflix' else {}
    if metadata.get('kind') and metadata['kind']!=kind:return {}
    if item.get('source')=='netflix' and not (metadata.get('year') or year or item.get('doubanId') or item.get('imdbId')):return {}
    imdb_year=metadata.get('year') or year
    result = {'netflixYear':metadata['year'],'netflixKind':metadata['kind'],'netflixMetadataAt':item.get('netflixMetadataAt') if age_hours(item.get('netflixMetadataAt'),now)<30*24 else now.isoformat(timespec='seconds')} if metadata.get('year') else {}
    ident = identity(item)
    sid = str(item.get('doubanId') or (ident[1] if ident and ident[0]=='movie' else ''))
    season = re.search(r':\s*Season\s+(\d+)',original,re.I)
    season = int(season[1]) if season else None
    if not season or season==1:year=metadata.get('year') or year
    try:
        candidates=[{'id':sid}] if sid.isdigit() else request('https://movie.douban.com/j/subject_suggest',{'q':item.get('nameZh') or title})
        matches={}
        for row in candidates[:5]:
            rid=str(row.get('id') or '')
            if not rid.isdigit(): continue
            if not sid and normalized(title) not in {normalized(row.get('title')),normalized(row.get('sub_title'))}: continue
            if not sid and bool(row.get('episode')) != (kind=='tv'): continue
            if year and row.get('year') and year!=str(row['year']): continue
            data=request(f'https://m.douban.com/rexxar/api/v2/movie/{rid}')
            if str(data.get('id'))!=rid or bool(data.get('is_tv') or data.get('subtype')=='tv')!=(kind=='tv'): continue
            if year and str(data.get('year') or '')!=year: continue
            names={normalized(x) for x in [data.get('title'),data.get('original_title'),*(data.get('aka') or [])] if x}
            if not sid and normalized(title) not in names: continue
            if season:
                numeral={1:'一',2:'二',3:'三',4:'四',5:'五',6:'六',7:'七',8:'八',9:'九',10:'十'}.get(season,str(season))
                title_season=re.search(r'第([^季]+)季',data.get('title') or '')
                if title_season and title_season[1] not in (numeral,str(season)): continue
                if season>1 and not title_season: continue
            matches[rid]=data
        if len(matches)==1:
            rid,data=next(iter(matches.items())); details=parse_details(data)
            result.update({**details,'doubanId':rid,'doubanUrl':f'https://movie.douban.com/subject/{rid}/'})
            if is_chinese(data.get('title')): result['nameZh']=data['title']
    except (requests.RequestException,ValueError,TypeError,KeyError): pass
    # IMDb rates a whole series. A Netflix season's Douban year is not its debut year.
    wanted_imdb = item.get('source')=='netflix' or item.get('countryCode') in ('US','GB') or item.get('_foreign')
    if wanted_imdb:
        imdb = item.get('imdbId')
        if not re.fullmatch(r'tt\d{7,10}',str(imdb or '')):
            try:
                known = re.search(r'/shows/(\d+)',item.get('sourceUrl') or item.get('url') or '')
                if kind=='tv':
                    shows=[{'show':request(f'https://api.tvmaze.com/shows/{known[1]}')}] if known else request('https://api.tvmaze.com/search/shows',{'q':title})
                    found={row['show'].get('externals',{}).get('imdb') for row in shows[:8] if normalized(row['show'].get('name'))==normalized(title) and (not imdb_year or not metadata.get('year') and season and season>1 or str(row['show'].get('premiered') or '')[:4]==imdb_year)}
                else:
                    data=request(f'https://v3.sg.media-imdb.com/suggestion/x/{quote(title.casefold(),safe="")}.json')
                    found={row.get('id') for row in data.get('d',[]) if row.get('qid') in ('movie','tvMovie') and normalized(row.get('l'))==normalized(title) and (not (imdb_year or result.get('year')) or str(row.get('y'))==str(imdb_year or result['year']))}
                found={x for x in found if re.fullmatch(r'tt\d{7,10}',str(x or ''))}
                if len(found)==1: imdb=next(iter(found))
            except (requests.RequestException,ValueError,TypeError,KeyError): pass
        if re.fullmatch(r'tt\d{7,10}',str(imdb or '')): result['imdbId']=imdb
    return result


def enrich_ratings(payload, previous, *, resolver=resolve_title, imdb_collector=collect_imdb, now=None, budget=None, seconds=85):
    now=now or datetime.now(timezone.utc);stamp=now.isoformat(timespec='seconds');deadline=monotonic()+seconds
    old=previous.get('ratingCatalog') or {}; targets={}; kinds={}
    lists={key:rows for key,rows in payload.items() if isinstance(rows,list) and not key.startswith('book')}
    # Prioritize the current heat charts and Netflix before catalogue-only titles.
    ordered=sorted(lists.items(),key=lambda pair:(0 if pair[0]=='tvList' else 1 if pair[0].startswith('netflix') else 2))
    for rank in range(20):
      for key,rows in ordered:
        if key.startswith('box') or rank>=len(rows):continue
        kind='tv' if key.startswith(('tv','show','netflixTv')) else 'movie'
        item=rows[rank]
        if key=='tvAmerican':item['_foreign']=True
        ident=identity(item); cachekey=f'douban:{ident[1]}' if ident and ident[0]=='movie' else f'{kind}:{item.get("originalName") or item.get("name")}:{item.get("year") or ""}'
        targets.setdefault(cachekey,[]).append(item);kinds[cachekey]=kind
    for item in (payload.get('tvSchedule') or {}).get('catalog',{}).values():
        cachekey=f'douban:{item["doubanId"]}' if item.get('doubanId') else f'tv:{item.get("originalName")}:{item.get("year") or ""}'
        targets.setdefault(cachekey,[]).append(item);kinds[cachekey]='tv'
    budget=budget if budget is not None else 32 if old else 64
    cache={key:dict(old.get(key) or {}) for key in list(targets)[:300]}; pending=[]
    for key,items in targets.items():
        if key not in cache:continue
        item=items[0]
        has_rate=bool(item.get('doubanRate') or identity(item) and item.get('rate') and str(item['rate']).replace('.','',1).isdigit() and 0<float(item['rate'])<=10)
        needs_imdb=item.get('source')=='netflix' or item.get('_foreign') or item.get('countryCode') in ('US','GB')
        if (cache[key] or not has_rate or needs_imdb and not item.get('imdbId')) and age_hours(cache[key].get('attemptedAt'),now)>=20:pending.append(key)
    pending.sort(key=lambda key: bool(cache[key].get('attemptedAt')))
    def resolve(key):
        if monotonic()>deadline:return key,None
        seed={**{field:value for field,value in cache[key].items() if field in ('doubanId','imdbId','netflixYear','netflixKind','netflixMetadataAt')},**targets[key][0]}
        try:return key,resolver(seed,kinds[key])
        except (requests.RequestException,ValueError,TypeError,KeyError):return key,{}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for key,result in pool.map(resolve,pending[:budget]):
            if result is not None:
                cache[key]['attemptedAt']=stamp
                if result:
                    cache[key].update(result);cache[key]['updatedAt']=stamp
                    if result.get('doubanRate'):cache[key]['doubanRatingAt']=stamp
    for key,items in targets.items():
        record=cache.get(key) or {}
        if age_hours(record.get('updatedAt'),now)>14*24:record={}
        for item in items:
            for field in ('doubanId','doubanUrl','doubanRate','doubanRatingCount','imdbId'):
                if record.get(field) and not item.get(field):item[field]=record[field]
            if record.get('doubanRate'):item['doubanRatingAt']=record.get('doubanRatingAt') or record.get('updatedAt','')
            if record.get('nameZh'):
                if item.get('source')=='netflix' and not is_chinese(item.get('name')):
                    item['originalName']=item.get('name');item['name']=record['nameZh']
                else:item.setdefault('nameZh',record['nameZh'])
            for field in ('intro','actors','creators','genres'):
                if record.get(field):item[field]=prefer_chinese(item.get(field),record[field])
            item.pop('_foreign',None)
    all_items=[item for items in targets.values() for item in items]
    imdb=imdb_collector({item['imdbId'] for item in all_items if item.get('imdbId')},previous,now=now)
    payload['imdbRatings']=imdb;payload['ratingCatalog']={key:value for key,value in cache.items() if value}
    for item in all_items:
        rating=(imdb.get('entries') or {}).get(item.get('imdbId'))
        if rating:item.update({'imdbRating':rating['value'],'imdbVotes':rating['votes'],'imdbRatingAt':imdb.get('updatedAt',''),'imdbDataDate':imdb.get('dataDate','')})
        else:
            for field in ('imdbRating','imdbVotes','imdbRatingAt','imdbDataDate'):item.pop(field,None)
    return payload

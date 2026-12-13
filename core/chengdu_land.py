"""Chengdu public land results: exact parcel/use matching, no listing prices.

The collector runs in Actions. KV contains compressed parsed evidence, never
whole HTML pages or a per-request snapshot. The website is only read publicly.
"""
import base64
import calendar
import datetime as dt
import gzip
import hashlib
import json
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from urllib.parse import urljoin, urlparse, parse_qs, urlencode

import requests
from bs4 import BeautifulSoup

BASE = 'https://www.cdggzy.com/sitenew/notice/LandTrade/'
LIST = BASE + 'List.aspx'
CONTENT = BASE + 'LandNoticeContent.aspx?id='
SCHEMA = 'chengdu-land-parcels-v1'
GROUP = 'estate_chengdu_land'
REGIONS = {'成都市', '市本级', '锦江区', '青羊区', '金牛区', '武侯区', '成华区', '高新区',
    '成都高新区', '天府新区', '四川天府新区', '成都东部新区', '龙泉驿区', '青白江区', '新都区',
    '温江区', '双流区', '郫都区', '新津区', '新津县', '简阳市', '都江堰市', '彭州市', '邛崃市',
    '崇州市', '金堂县', '大邑县', '蒲江县'}
NOT_SOLD = re.compile(r'流拍|终止|中止|撤销|未成交|无竞买|无人竞|无人应价|无人报价|流标|无人报名')


def land_transport(url, data, relay):
    """Two canonical public resources; never pass an arbitrary URL to the VPS."""
    parsed = urlparse(url)
    if (parsed.scheme != 'https' or parsed.hostname != 'www.cdggzy.com' or parsed.port
            or parsed.username or parsed.password or parsed.fragment):
        raise ValueError('Non-canonical official land resource rejected')
    if parsed.path == '/sitenew/notice/LandTrade/List.aspx' and not parsed.query:
        resource = '/chengdu-land/list'
    elif (parsed.path == '/sitenew/notice/LandTrade/LandNoticeContent.aspx'
            and re.fullmatch(r'id=[A-Za-z0-9]{1,40}', parsed.query) and data is None):
        resource = '/chengdu-land/detail?' + parsed.query
    else:
        raise ValueError('Only land list/form search and exact notice IDs are allowed')
    if data is not None and (not isinstance(data, dict) or len(urlencode(data).encode()) > 65536):
        raise ValueError('Public land form exceeds 64KB bound')
    if relay:
        from core.chengdu_public import RELAY_BASE
        if relay[0] != RELAY_BASE or not relay[1] or any(c in relay[1] for c in '\r\n\0'):
            raise ValueError('Land relay must reuse the fixed existing authenticated endpoint')
    return (relay[0] + resource, {'X-Crawler-Secret': relay[1]}) if relay else (url, {})


def compact(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text or ''))).replace('：', ':').replace('—', '-').replace('－', '-')


def parcel_code(text):
    code = compact(text).upper()
    code = re.sub(r'\(([A-Z]\d+(?:-\d+)?)号地块\)$', r'(\1)', code)
    return code if ((re.search(r'(?:19|20)\d{2}', code) and re.search(r'[A-Z]', code)) or
        re.fullmatch(r'\d{12}GB\d{5}(?:\(BZD\)|BZD)?|(?:CGZ\d{2}|XGY)-\d{1,5}|(?:新地挂)?\[20\d\d\]-\d+号?', code)) and len(code) < 100 else None


def hash_data(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def encode_ledger(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return json.dumps({'schema': SCHEMA, 'encoding': 'gzip-base64', 'sha256': hashlib.sha256(raw).hexdigest(),
        'data': base64.b64encode(gzip.compress(raw, mtime=0)).decode()}, separators=(',', ':'))


def decode_ledger(text):
    envelope = json.loads(text)
    if envelope.get('schema') != SCHEMA or envelope.get('encoding') != 'gzip-base64':
        raise ValueError('Unknown land ledger schema')
    raw = gzip.decompress(base64.b64decode(envelope['data'], validate=True))
    if len(raw) > 12 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != envelope['sha256']:
        raise ValueError('Invalid land ledger checksum/size')
    return json.loads(raw)


def grid(table):
    """Expand actual rowspan/colspan, not guessed field offsets."""
    result, spans = [], {}
    for tr in table.find_all('tr'):
        if tr.find_parent('table') is not table:
            continue
        row, col = [], 0
        cells = iter(tr.find_all(['td', 'th'], recursive=False))
        cell = next(cells, None)
        while cell is not None or any(c >= col for c in spans):
            if col in spans:
                value, remaining = spans[col]
                row.append(value)
                if remaining == 1: del spans[col]
                else: spans[col] = (value, remaining - 1)
                col += 1
                continue
            if cell is None:
                row.append(''); col += 1
                continue
            value = cell.get_text(' ', strip=True)
            width, height = int(cell.get('colspan', 1)), int(cell.get('rowspan', 1))
            if not 1 <= width <= 30 or not 1 <= height <= 300:
                raise ValueError('Land table span outside bounds')
            for _ in range(width):
                row.append(value)
                if height > 1: spans[col] = (value, height - 1)
                col += 1
            cell = next(cells, None)
        result.append(row)
    return result


def table_rows(soup, result=False):
    for table in soup.select('table'):
        rows = grid(table)
        header_at = next((i for i, r in enumerate(rows[:8]) if any('宗地编号' in compact(c) for c in r)), None)
        if header_at is None:
            continue
        header = [compact(c) for c in rows[header_at]]
        code_col = next(i for i, c in enumerate(header) if '宗地编号' in c)
        is_result = any('成交价' in c for c in header)
        if is_result != result:
            continue
        for row in rows[header_at + 1:]:
            if code_col < len(row) and parcel_code(row[code_col]):
                yield header, row, code_col


def field(header, row, names):
    for name in names:
        for i, h in enumerate(header):
            if name in h and i < len(row):
                return row[i]
    return ''


def classify_use(text):
    text = compact(text)
    residential = bool(re.search(r'住宅|居住|商住|城镇住房', text))
    if residential:
        # Ancillary public facilities alone do not turn residential zoning into commercial land.
        return 'mixed' if re.search(r'商业|商服|商务|商住|零售|旅馆|混合', text) else 'residential'
    if re.search(r'工业|商业|商服|商务|仓储|教育|科研|公共|交通|公用|宗教|医疗|养老|体育|文化|社会福利|加油|绿地|停车场|社区服务|旅馆用地|批发市场用地|机场用地|供热用地|其[他它]服务设施用地|新型产业用地|文体娱乐用地|供应设施用地|医卫慈善用地|殡葬用地|娱乐康体设施用地', text):
        return 'other'
    return 'unknown'


def area(text, implicit_square_metres=False):
    text = compact(text).replace(',', '')
    sqm = re.search(r'(\d+(?:\.\d+)?)(?:平方米|㎡|m2|M2)', text)
    mu = re.search(r'(\d+(?:\.\d+)?)亩', text)
    if sqm:
        value = Decimal(sqm[1])
    elif implicit_square_metres and re.match(r'^\d', text):
        value = Decimal(re.match(r'\d+(?:\.\d+)?', text)[0])
    elif mu:
        value = Decimal(mu[1]) * Decimal(2000) / Decimal(3)
    else:
        raise ValueError('Net land area/unit missing')
    if not 0 < value < 10000000:
        raise ValueError('Land area outside explicit bounds')
    return round(float(value), 6)


def price(text, header='', original_start=''):
    text = compact(text).replace(',', '')
    if NOT_SOLD.search(text):
        return None
    # NFKC folds ㎡ to m2. Legacy tables also use "万/亩" and "(万元/亩)".
    units = r'(亿元|万元/亩|万/亩|万元(?!/)|元/平方米|元/[mM]2|元/亩)'
    match = re.search(r'(\d+(?:\.\d+)?)\(?'+units, text)
    if not match and re.fullmatch(r'\d+(?:\.\d+)?', text):
        header_unit = re.search(units, compact(header))
        if header_unit:
            match = re.fullmatch(r'(\d+(?:\.\d+)?)'+units, text + header_unit[1])
    if not match or Decimal(match[1]) <= 0:
        raise ValueError('Successful result price/unit missing')
    value, unit = float(match[1]), match[2]
    kind = {'万元/亩': 'mu', '万/亩': 'mu', '元/亩': 'mu_yuan', '万元': 'total_wan', '亿元': 'total_yi'}.get(unit)
    if unit in ('元/平方米', '元/m2', '元/M2'):
        kind = 'floor' if '楼面' in compact(text + header + original_start) else 'land_m2'
    if kind == 'mu_yuan': value, kind = value / 10000, 'mu'
    return [kind, value]


def notice_id(url):
    parsed = urlparse(urljoin(BASE, url))
    ids = parse_qs(parsed.query).get('id', [])
    if parsed.hostname != 'www.cdggzy.com' or parsed.path != '/sitenew/notice/LandTrade/LandNoticeContent.aspx' or len(ids) != 1 or not re.fullmatch('[A-Za-z0-9]{1,40}', ids[0]):
        raise ValueError('Unexpected official land detail URL')
    # The legacy backend treats some uppercase UUIDs as case-sensitive.
    return ids[0]


def notice_meta(html):
    soup = BeautifulSoup(html, 'html.parser')
    title = soup.select_one('.detail-title')
    stamp = soup.select_one('.title-date')
    if not title or not stamp or not re.search(r'20\d{2}-\d{2}-\d{2}', stamp.get_text()):
        raise ValueError('Not a complete public land notice')
    links = []
    for el in soup.select('[onclick]'):
        onclick = el.get('onclick', '')
        match = re.search(r'(/sitenew/notice/LandTrade/LandNoticeContent\.aspx\?id=[A-Za-z0-9]+)', onclick)
        if match:
            label = el.get_text(' ', strip=True)
            links.append([notice_id(match[1]), label])
    return soup, title.get_text(' ', strip=True), re.search(r'20\d{2}-\d{2}-\d{2}', stamp.get_text())[0], links


def original_parcels(html, origin_id):
    soup, _, _, _ = notice_meta(html)
    result = {}
    for header, row, code_col in table_rows(soup):
        code = parcel_code(row[code_col])
        use = field(header, row, ['土地用途', '用地性质', '使用性质'])
        if not use:
            continue
        area_col = next((i for i, label in enumerate(header)
                         if re.search(r'^(?:净用地面积|宗地面积|用地面积|出让面积)', label)), None)
        if area_col is None or area_col >= len(row):
            continue
        implicit = bool(re.search(r'平方米|[mM]2', header[area_col]))
        result[code] = {'use': compact(use), 'origin': origin_id,
            'location': compact(field(header, row, ['宗地位置'])).removeprefix('四川'),
            'start': compact(field(header, row, ['起叫价', '起始价', '起价'])),
            'area': area(row[area_col], implicit)}
    return result


def parse_result(html, id, region, fetch, legacy=None):
    soup, title, published, links = notice_meta(html)
    if '结果' not in title:
        raise ValueError('Not a result notice')
    if re.search(r'探矿权|采矿权|矿业权', title):
        return {'id': id, 'published': published, 'region': region, 'excluded': 'mineral-right-not-land', 'rows': []}
    matches = re.findall(r'(20\d{2})年(\d{1,2})月(\d{1,2})日', compact(title))
    title_day = dt.date(*map(int, matches[0])).isoformat() if len(matches) == 1 else None
    origins = [(nid, label) for nid, label in links if re.search(r'拍卖公告|挂牌公告|交易公告', label)]
    plans, changes = {}, []
    pending = []
    for header, row, code_col in table_rows(soup, result=True):
        code = parcel_code(row[code_col])
        sold_text = field(header, row, ['成交价'])
        buyer = field(header, row, ['竞得人', '受让人'])
        failed = bool(NOT_SOLD.search(compact(sold_text + buyer)))
        # Keep the space in "2019/10/8 14:02:13": compacting would read day 81.
        day_text = unicodedata.normalize('NFKC', field(header, row, ['成交时间', '成交日期'])).strip()
        day_match = re.search(r'(20\d{2})\s*[-年/.]\s*(\d{1,2})\s*[-月/.]\s*(\d{1,2})(?!\d)', day_text)
        day = dt.date(*map(int, day_match.groups())).isoformat() if day_match else title_day
        use = compact(field(header, row, ['土地用途', '用地性质']))
        pending.append({'code': code, 'date': day, 'published': published, 'status': 'failed' if failed else 'sold',
            'location': compact(field(header, row, ['宗地位置'])).removeprefix('四川'),
            'use': use, 'kind': classify_use(use), 'price_text': sold_text, 'header': next((h for h in header if '成交价' in h), ''),
            'area_text': field(header, row, ['净用地面积', '宗地面积', '出让面积']), 'notice': id, 'region': region})
    if not pending:
        raise ValueError('Result parcel table missing')
    if any(r['status'] == 'sold' and r['kind'] != 'other' for r in pending):
        for nid, _ in origins:
            plans.update(original_parcels(fetch(nid), nid))
        for nid, label in links:
            if '变更公告' not in label:
                continue
            html_change = fetch(nid)
            amended = original_parcels(html_change, nid)
            plans.update(amended)
            text = BeautifulSoup(html_change, 'html.parser').get_text('', strip=True)
            if re.search(r'土地用途|用地性质|净用地面积|出让面积', text) and re.search(r'调整|更正|变更为', text) and not amended:
                changes.append(nid)
    order = {nid: i for i, (nid, _) in enumerate(links)}
    for row in pending:
        plan = plans.get(row['code'])
        # A bracketed local lot suffix can be absent from a result. Require
        # exact site and area within the same linked notice, never fuzzy search.
        if not plan and re.fullmatch(r'PD20\d\d-\d+', row['code']) and row['location']:
            candidates = [p for k, p in plans.items()
                          if re.fullmatch(re.escape(row['code']) + r'\([A-Z]\d+(?:-\d+)?\)', k)
                          and p['location'] == row['location']]
            if len(candidates) == 1:
                try:
                    if abs(area(row['area_text']) - candidates[0]['area']) <= .15:
                        plan = candidates[0]
                except ValueError:
                    pass
        if (legacy and not origins and row['status'] == 'sold' and row['kind'] != 'other'
                and published < '2018-01-01'):
            plan = legacy.match(row, title)
        row['origin'] = plan['origin'] if plan else (origins[0][0] if len(origins) == 1 else '')
        row['rank'] = order.get(id, 0)
        if row['status'] == 'sold':
            try:
                if row['kind'] != 'other':
                    if not plan:
                        raise ValueError('Exact parcel/use match to original announcement missing')
                    if changes:
                        raise ValueError('Unstructured material amendment requires review')
                    if row['use'] and row['kind'] != classify_use(plan['use']):
                        raise ValueError('Result/original use conflict')
                    row.update(use=plan['use'], kind=classify_use(plan['use']))
                if row['kind'] == 'other':
                    row['status'] = 'excluded'
                    continue
                if not row['date']:
                    raise ValueError('Transaction day missing; publication is not transaction date')
                row['area'] = area(row['area_text'])
                if plan and abs(row['area'] - plan['area']) > .15:
                    raise ValueError('Original/result net land area conflict')
                if plan and row['location'] and row['location'] == plan['location']:
                    street = re.match(r'(.+?街道)', row['location'])
                    if street:
                        row['verifiedStreet'] = street[1]
                row['price'] = price(row['price_text'], row['header'], plan['start'] if plan else '')
                if row['price'] is None or row['kind'] == 'unknown':
                    raise ValueError('Result status/use unresolved')
            except ValueError as exc:
                row['status'], row['error'] = 'unresolved', str(exc)
    for row in pending:
        for key in ('price_text', 'header', 'area_text', 'location'): row.pop(key, None)
    return {'id': id, 'published': published, 'region': region, 'rows': pending,
        'digest': hash_data(pending)}


def aggregate(notices):
    """Newest result per parcel/original wins; identical cross-posts count once."""
    by_sale, notice_errors = {}, set()
    for notice in notices.values():
        if notice.get('error'):
            notice_errors.add(notice['published'][:7])
        for row in notice['rows']:
            key = (row['origin'] or row['notice'], row['code'])
            rank = (row['published'], row.get('rank', 0), row['notice'])
            if key not in by_sale or rank > by_sale[key][0]:
                by_sale[key] = (rank, row)
    dedup, conflicts, blocked = {}, [], set(notice_errors)
    for _, row in by_sale.values():
        if row['status'] == 'unresolved':
            blocked.add((row.get('date') or row['published'])[:7])
            continue
        if row['status'] != 'sold' or row['kind'] not in ('residential', 'mixed'):
            continue
        key = (row['code'], row['date'])
        previous = dedup.get(key)
        if previous and any(previous[k] != row[k] for k in ('kind', 'area', 'price')):
            conflicts.append(key)
            blocked.add(row['date'][:7])
        else:
            dedup[key] = row
    # Two successful dates for a unique parcel code under different originals
    # cannot automatically be called two sales; quarantine rather than double count.
    codes = {}
    for key, row in dedup.items(): codes.setdefault(key[0], []).append(row)
    for code, rows in codes.items():
        if len({r['date'] for r in rows}) > 1:
            # Same printed number, independently verified different sites.
            if (all(r.get('verifiedStreet') and r.get('origin') for r in rows)
                    and len({r['verifiedStreet'] for r in rows}) == len(rows)
                    and all(abs(a['area'] - b['area']) > .15
                            for i, a in enumerate(rows) for b in rows[i+1:])):
                continue
            conflicts.append((code, 'multiple-success-dates'))
            blocked.update(r['date'][:7] for r in rows)
    months = {}
    for row in dedup.values():
        month = row['date'][:7]
        if month in blocked: continue
        months.setdefault(month, {}).setdefault(row['kind'], []).append(row)
    for categories in months.values():
        for parcels in categories.values():
            parcels.sort(key=lambda r: (r['code'], r['date'], r['notice']))
    return months, {'blockedMonths': sorted(blocked), 'conflicts': conflicts,
        'uniqueSuccessfulResidentialParcels': len(dedup), 'matchedResultRows': len(by_sale)}


def monthly_release(month, categories, ledger_hash):
    import statistics
    from core.macro_core_sources import row
    day = dt.date(int(month[:4]), int(month[5:]), calendar.monthrange(int(month[:4]), int(month[5:]))[1]).isoformat()
    records = []
    for kind, parcels in sorted(categories.items()):
        label = '纯住宅' if kind == 'residential' else '含住宅混合用地'
        records.extend([row(kind + '_count', label + '成交宗数', len(parcels), day, '宗', quality='derived'),
            row(kind + '_area', label + '净用地面积', sum(p['area'] for p in parcels) / 10000, day, '万平方米', quality='derived')])
        for price_kind, suffix, unit in [('floor', '楼面单价中位数', '元/平方米'), ('mu', '亩单价中位数', '万元/亩')]:
            values = [p['price'][1] for p in parcels if p['price'][0] == price_kind]
            if values:
                records.append(row(kind + '_' + price_kind + '_median', label + '·公告' + suffix,
                    statistics.median(values), day, unit, quality='derived'))
    return {'group': GROUP, 'url': LIST + '#verified-month=' + month,
        'title': '成都已核验住宅相关土地成交·' + month, 'source': '成都公共资源交易中心（原用途匹配、宗地去重后汇总）',
        'publishedDate': None, 'publishedAt': None, 'schema': SCHEMA,
        'text': json.dumps({'month': month, 'ledgerHash': ledger_hash, 'parcels': {k: len(v) for k, v in categories.items()}}, sort_keys=True),
        'records': records}


class LegacyPlans:
    """Early results lack process links. Never infer use from a parcel code."""
    def __init__(self):
        self.plans, self.changes, self.unreadable = {}, [], []

    def add(self, entry, html, category):
        soup, title, day, _ = notice_meta(html)
        if day != entry['published']:
            raise ValueError('Legacy plan publication date mismatch')
        if category == '4':
            self.changes.append((day, compact(soup.get_text()).upper()))
            return
        if '出让' not in title or '结果' in title:
            return
        for code, plan in original_parcels(html, entry['id']).items():
            self.plans.setdefault((category, code), []).append((day, plan))

    def match(self, row, title):
        category = '7' if '拍卖' in title else '8' if '挂牌' in title else None
        code, day = row['code'], row['date'] or row['published']
        candidates = [(published, plan) for published, plan in self.plans.get((category, code), [])
                      if published <= day]
        if len(candidates) != 1:
            return None
        published, plan = candidates[0]
        if any(published <= stamp <= row['published'] and code in text
               and re.search('用途|用地性质|面积|终止|撤销|取消', text) for stamp, text in self.changes):
            return None
        try:
            if abs(area(row['area_text']) - plan['area']) > .15:
                return None
        except ValueError:
            return None
        return plan


class LandClient:
    def __init__(self, workers=3, relay=None):
        from core.chengdu_public import chengdu_relay_config
        self.relay = chengdu_relay_config() if relay is None else relay
        self.local = threading.local()
        self.workers = min(3, max(1, workers))
        self.cache, self.lock, self.requests = {}, threading.Lock(), 0

    def session(self):
        if not hasattr(self.local, 'session'):
            self.local.session = requests.Session()
            self.local.session.trust_env = False
            self.local.session.headers['User-Agent'] = 'Mozilla/5.0'
        return self.local.session

    def request(self, url, data=None):
        target, headers = land_transport(url, data, self.relay)
        for attempt in range(3):
            try:
                response = self.session().request('POST' if data is not None else 'GET', target, data=data, headers=headers,
                    timeout=(10, 25), allow_redirects=False)
                with self.lock: self.requests += 1
                if self.relay and response.status_code == 404:
                    raise ValueError('Land relay routes unavailable; hot reload the reviewed Caddy config first')
                if response.status_code in (401, 403, 412, 429):
                    raise ValueError(f'Land {"relay" if self.relay else "official"} access unavailable: HTTP {response.status_code}')
                response.raise_for_status()
                if response.status_code != 200 or len(response.content) > 4 * 1024 * 1024:
                    raise ValueError('Unexpected official land response')
                if self.relay and response.headers.get('X-Chengdu-Land-Relay') != 'vps-caddy':
                    raise ValueError('Land relay marker missing; response not certified')
                return response.content.decode('utf-8-sig')
            except requests.RequestException:
                if attempt == 2: raise
                time.sleep(1 + attempt * 2)

    def fetch(self, id):
        with self.lock:
            if id in self.cache: return self.cache[id]
        text = self.request(CONTENT + id)
        with self.lock: self.cache[id] = text
        return text

    def discover(self, start_year, end_year, max_pages=70, *, category='2'):
        if category not in ('2', '7', '8', '4'):
            raise ValueError('Unsupported public land notice category')
        soup = BeautifulSoup(self.request(LIST), 'html.parser')
        seen, expected, count = set(), None, 0
        for page in range(1, max_pages + 1):
            data = {x['name']: x.get('value', '') for x in soup.select('input[name]')}
            data.pop('btnSearch' if page > 1 else 'btnChangePage', None)
            data.update(PageSize='50', PageIndex=str(page), displaytypeval=category,
                divpudate='5', startDate=f'{start_year}-01-01', endDate=f'{end_year}-12-31',
                **({'btnChangePage': ''} if page > 1 else {'btnSearch': ''}))
            soup = BeautifulSoup(self.request(LIST, data), 'html.parser')
            total = soup.select_one('#TotalRecords')
            index = soup.select_one('#PageIndex')
            if not total or not index or index.get('value') != str(page):
                raise ValueError('Official land pagination changed')
            expected = int(total['value']) if expected is None else expected
            if int(total['value']) != expected:
                raise ValueError('Land list changed during pagination')
            entries = []
            for el in soup.select('.list-row'):
                title = el.select_one('[onclick]')
                if not title: continue
                match = re.search(r'(/sitenew/notice/LandTrade/LandNoticeContent\.aspx\?id=[A-Za-z0-9]+)', title['onclick'])
                cells = el.select('.list-item')
                if not match or len(cells) < 4: raise ValueError('Official result list schema changed')
                id, date = notice_id(match[1]), cells[-1].get_text(strip=True)
                dt.date.fromisoformat(date)
                if not start_year <= int(date[:4]) <= end_year:
                    raise ValueError('Official land date filter not applied')
                if id in seen: raise ValueError('Repeated land page; refusing incomplete history')
                seen.add(id); count += 1
                entries.append({'id': id, 'published': date, 'region': compact(cells[0].get_text()).strip('【】'),
                    'title': title.get_text(' ', strip=True)})
            if not entries: raise ValueError('Empty land page before advertised total')
            for entry in entries:
                if start_year <= int(entry['published'][:4]) <= end_year and entry['region'] in REGIONS:
                    yield entry
            if count == expected:
                return
            if count > expected or len(entries) != 50:
                raise ValueError('Land list differs from advertised count')
        raise ValueError('Land page budget exhausted before requested range')

    def legacy_plans(self, end_year):
        index = LegacyPlans()
        for category in ('4', '7', '8'):
            entries = list(self.discover(2013, min(2017, end_year), category=category))
            if not entries:
                raise ValueError('Legacy land index missing; refusing partial matching')
            def load(entry):
                html = self.fetch(entry['id'])
                try:
                    index.add(entry, html, category)
                except ValueError:
                    if category == '4':
                        raise
                    index.unreadable.append(entry['id'])
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                list(pool.map(load, entries))
        return index

    def collect(self, entries, legacy=None):
        def parse(entry):
            try:
                result = parse_result(self.fetch(entry['id']), entry['id'], entry['region'], self.fetch, legacy)
                if result['published'] != entry['published']:
                    raise ValueError('List/detail publication date mismatch')
                return result
            except Exception as exc:
                return {'id': entry['id'], 'published': entry['published'], 'region': entry['region'],
                    'error': type(exc).__name__ + ': ' + str(exc)[:180], 'rows': []}
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            yield from pool.map(parse, entries)

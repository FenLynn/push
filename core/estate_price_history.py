"""NBS monthly price tables, including pre-2016 layouts and size bands.

The government search service discovers URLs only. Observations always come
from the NBS article itself, never a search snippet or third-party price feed.
"""
import re
import statistics
import time
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from core.macro_core_sources import row
from core.macro_core_sources import month_end

SEARCH = 'https://api.so-gov.cn/query/s'
TITLE = re.compile(r'(20\d{2})年(\d{1,2})月份70个大中城市.{0,40}住宅销售价格变动情况')
BANDS = [('le90', '90㎡及以下'), ('90_144', '90—144㎡'), ('gt144', '144㎡以上')]
CITY_NAMES = set('北京 天津 石家庄 太原 呼和浩特 沈阳 大连 长春 哈尔滨 上海 南京 杭州 宁波 合肥 福州 厦门 南昌 济南 青岛 郑州 武汉 长沙 广州 深圳 南宁 海口 重庆 成都 贵阳 昆明 西安 兰州 西宁 银川 乌鲁木齐 唐山 秦皇岛 包头 丹东 锦州 吉林 牡丹江 无锡 扬州 徐州 温州 金华 蚌埠 安庆 泉州 九江 赣州 济宁 洛阳 平顶山 宜昌 襄阳 常德 韶关 湛江 桂林 北海 三亚 泸州 南充 遵义 大理 岳阳 惠州 烟台 襄樊'.split())


def article_identity(title):
    match = TITLE.search(title)
    if not match or int(match[1]) < 2011 or not 1 <= int(match[2]) <= 12:
        return None
    return f'{match[1]}-{int(match[2]):02d}'


def discover_price_articles(session, since=2011, pages=24):
    found = {}
    # Both title generations, including the extra half-month tables in 2016.
    for query in ('70个大中城市住宅销售价格变动情况', '70个大中城市商品住宅销售价格变动情况'):
        for page in range(1, pages + 1):
            response = session.post(SEARCH, data={'siteCode': 'bm36000002', 'qt': query,
                'page': page, 'pageSize': 50, 'tab': ''}, headers={
                'Origin': 'https://www.stats.gov.cn', 'Referer': 'https://www.stats.gov.cn/'},
                timeout=30, allow_redirects=False)
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError('NBS search redirect/incomplete response')
            payload = response.json()
            docs = payload.get('resultDocs')
            if not isinstance(docs, list) or not isinstance(payload.get('totalHits'), int):
                raise ValueError('NBS search schema changed')
            for item in docs:
                data = item.get('data', {})
                title = BeautifulSoup(data.get('titleO') or data.get('title', ''), 'html.parser').get_text()
                month = article_identity(title)
                url = str(data.get('url', '')).replace('http://', 'https://', 1)
                parsed = urlparse(url)
                if not month or int(month[:4]) < since or parsed.hostname != 'www.stats.gov.cn':
                    continue
                if not parsed.path.startswith(('/sj/', '/xxgk/sjfb/')):
                    continue  # Consultation answers are not statistical releases.
                if parsed.scheme != 'https' or not parsed.path.endswith('.html') or parsed.query or parsed.fragment:
                    continue
                # Same article can be mirrored under information disclosure.
                priority = (not parsed.path.startswith('/sj/zxfb/'), not parsed.path.startswith('/sj/'), url)
                if month not in found or priority < found[month][0]:
                    found[month] = (priority, title, url)
            if not docs or page * 50 >= payload['totalHits']:
                break
            time.sleep(.25)
    if not found:
        raise ValueError('No NBS historical article URLs discovered')
    return [(month, title, url) for month, (_, title, url) in sorted(found.items())]


def _compact(text):
    return re.sub(r'\s+', '', text).replace('＊', '*')


def _table_kind(table, report_date):
    # A heading may be inside the old table or in a preceding paragraph. Do not
    # read a containing paragraph that includes other tables and their values.
    heading = table.get_text('', strip=True)[:180]
    if not re.search(r'(新建|二手).*住宅.*指数', heading):
        for p in table.find_all_previous(['p', 'h2', 'h3'], limit=18):
            if p.find_parent('table') or p.find('table'):
                continue
            candidate = _compact(p.get_text('', strip=True))
            if len(candidate) < 180 and re.search(r'(新建|二手).*住宅.*指数', candidate):
                heading = candidate
                break
    heading = _compact(heading)
    if re.search(r'15个|一线和热点二线', heading):
        return None  # Additional half-month subset is not the 70-city table.
    if '二手住宅' in heading:
        kind = 'second_hand'
    elif '新建商品住宅' in heading:
        kind = 'new_home'
    else:
        return None  # Pre-2016 inclusive new-housing table is a different scope.
    period = re.search(r'(20\d{2})年(\d{1,2})月', heading)
    date = month_end(period[1], period[2]) if period else report_date
    return date, kind, 'band' if '分类' in heading else 'total'


def parse_price_tables(body, numeric, report_date):
    tables = {}
    for table in body.select('table'):
        identity = _table_kind(table, report_date)
        if not identity:
            continue
        date, kind, scope = identity
        values = {}
        for tr in table.select('tr'):
            cells = [_compact(td.get_text('', strip=True)) for td in tr.find_all(['td', 'th'], recursive=False)]
            if scope == 'band':
                if len(cells) not in (7, 10):
                    continue
                segments = [(cells[0], cells[1:])]
            else:
                stride = 3 if len(cells) in (3, 6) else 5 if len(cells) in (5, 10) else 4 if len(cells) in (4, 8) else 0
                if not stride:
                    continue
                segments = [(cells[i], cells[i + 1:i + stride]) for i in range(0, len(cells), stride)]
            for city, numbers in segments:
                city = city.rstrip('*')
                if city not in CITY_NAMES:
                    continue
                # Headings cannot be mistaken for observations. Actual city
                # rows with missing numbers are rejected, not filled with zero.
                try:
                    if scope == 'total':
                        parsed = [numeric(n) for n in numbers[:2]]
                    else:
                        stride = len(numbers) // 3
                        parsed = [None if numbers[i * stride + j] in ('', '-', '—', '–', '--', '…')
                                  else numeric(numbers[i * stride + j]) for i in range(3) for j in (0, 1)]
                except ValueError:
                    if city in ('环比', '同比', '定基'):
                        continue
                    raise ValueError(f'Missing price observation: {date}/{kind}/{scope}/{city}') from None
                if city in values:
                    raise ValueError(f'Duplicate NBS city in {kind}/{scope}: {city}')
                values[city] = parsed
        if scope == 'total' and len(values) != 70:
            continue  # Additional 15-city half-month table; never substitute it.
        target = tables.setdefault(identity, {})
        for city, parsed in values.items():
            if city in target and target[city] != parsed:
                raise ValueError(f'Conflicting NBS tables: {date}/{kind}/{scope}/{city}')
            target[city] = parsed
    for kind in ('new_home', 'second_hand'):
        if (report_date, kind, 'total') not in tables:
            raise ValueError(f'Incomplete 70-city {kind}/total: 0')
    for (date, kind, scope), values in tables.items():
        if len(values) != 70 or not {'成都', '西安'}.issubset(values):
            raise ValueError(f'Incomplete 70-city {date}/{kind}/{scope}: {len(values)}')
    return tables


def price_releases(doc, body, date, numeric):
    tables = parse_price_tables(body, numeric, date)
    national, cities = [], {'chengdu': [], 'xian': []}
    for (point_date, kind, scope), city_rows in tables.items():
        label = '新房' if kind == 'new_home' else '二手房'
        legacy = 'new_house' if kind == 'new_home' else 'second_house'
        slices = [('', '', 0)] if scope == 'total' else [('_' + code, '·' + band, i * (len(next(iter(city_rows.values()))) // 3)) for i, (code, band) in enumerate(BANDS)]
        for suffix, band_label, offset in slices:
            if all(v[offset + 1] is not None for v in city_rows.values()):
                national.append(row(legacy + suffix + '_yoy', label + band_label + '同比中位数',
                    statistics.median(v[offset + 1] for v in city_rows.values()) - 100, point_date, '%', quality='derived'))
            if all(v[offset] is not None for v in city_rows.values()):
                national.append(row(legacy + suffix + '_rise_share', label + band_label + '环比上涨城市占比',
                    sum(v[offset] > 100 for v in city_rows.values()) / 70 * 100, point_date, '%', quality='derived'))
            for city, slug in [('成都', 'chengdu'), ('西安', 'xian')]:
                for i, term in enumerate(('mom', 'yoy')):
                    if city_rows[city][offset + i] is None:
                        continue
                    cities[slug].append(row(kind + suffix + '_' + term,
                        city + label + band_label + ('环比指数' if term == 'mom' else '同比指数'),
                        city_rows[city][offset + i], point_date, '指数'))
    doc = {**doc, 'schema': 'nbs-house-price-tables-v2'}
    yield {**doc, 'group': 'realestate', 'source': '国家统计局70城价格表（完整70城等权统计）', 'records': national}
    for slug, records in cities.items():
        yield {**doc, 'group': f'estate_{slug}_price', 'source': '国家统计局70城价格表（商品住宅；环比/同比基期=100）', 'records': records}

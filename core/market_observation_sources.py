"""Public first-party observations. No interpolation, synthetic quotes or database.

Each series has a fixed unit/grade/frequency. Historical seeds are first-seen
vintages, not a reconstruction of what the market knew on the publication day.
"""
from __future__ import annotations

import calendar
import csv
import datetime as dt
import hashlib
import io
import json
import math
import re
import time
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from core.macro_core_sources import OfficialMacroClient, document, month_end, row, parse_profit

NBS = 'https://www.stats.gov.cn/sj/zxfb/'
# Verified official articles no longer reachable from the current listing's
# finite pagination. No generated article IDs, scraped chart values or estimates.
NBS_HISTORY_SEEDS = {
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900190.html': '2018年12月中国采购经理指数运行情况',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900581.html': '2019年12月中国采购经理指数运行情况',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900951.html': '2020年12月中国采购经理指数运行情况',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900194.html': '2018年12月份居民消费价格同比上涨1.9%',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900958.html': '2020年12月份居民消费价格同比上涨0.2%',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1899820.html': '2017年居民收入和消费支出情况',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1899582.html': '2017年上半年居民收入和消费支出情况',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900203.html': '2018年居民收入和消费支出情况',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900600.html': '2019年居民收入和消费支出情况',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900368.html': '2019年上半年居民收入和消费支出情况',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900206.html': '2018年四季度全国工业产能利用率为76.0%',
    'https://www.stats.gov.cn/xxgk/sjfb/zxfb2020/202001/t20200117_1767740.html': '2019年四季度全国工业产能利用率',
    'https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900971.html': '2020年四季度全国工业产能利用率为78.0%',
}
GROUPS = ['pmistructure', 'coreprices', 'householdincome', 'capacity', 'materialprices',
          'foodprices', 'globalenergy', 'globalmetals', 'globalagri', 'globalfertilizer',
          'energyphysical', 'dollarfunding', 'reporates', 'usrealrates']


def compact(text):
    return re.sub(r'\s+', '', text).replace('(', '（').replace(')', '）')


def number(value):
    text = str(value).strip().replace(',', '').replace('−', '-')
    if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', text):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def cells(tr):
    return [compact(x.get_text('', strip=True)) for x in tr.find_all(['td', 'th'], recursive=False)]


def release(group, url, text, records, source, published=None, schema='market-observations-v1'):
    if not records:
        raise ValueError(f'No valid observations for {group}')
    return dict(group=group, url=url, text=text, records=records, source=source,
                publishedDate=published, publishedAt=None, schema=schema)


def nbs_date(title):
    year = re.search(r'(20\d{2})年', title)
    if not year:
        raise ValueError('NBS statistical year missing')
    month = re.search(r'年(\d{1,2})月份?', title)
    if month:
        return month_end(year[1], month[1])
    for words, m in [('前三季度', 9), ('第三季度', 9), ('三季度', 9), ('上半年', 6),
                     ('第二季度', 6), ('二季度', 6), ('第一季度', 3), ('一季度', 3), ('第四季度', 12), ('四季度', 12)]:
        if words in title:
            return month_end(year[1], m)
    if '年居民收入' in title or '年全国居民' in title:
        return month_end(year[1], 12)
    raise ValueError('NBS statistical period missing')


# Exact monitored specifications: a changed grade is NOT silently backspliced.
MATERIALS = {
    '螺纹钢（Φ20mm，HRB400E）': ('rebar_hrb400e', '螺纹钢 HRB400E', '吨'),
    '电解铜（1#）': ('copper_1', '电解铜 1#', '吨'),
    '铝锭（A00）': ('aluminum_a00', '铝锭 A00', '吨'),
    '锌锭（0#）': ('zinc_0', '锌锭 0#', '吨'),
    '液化天然气（LNG）': ('lng', '液化天然气', '吨'),
    '山西优混（5500大卡）': ('coal_5500', '动力煤 5500大卡', '吨'),
    '普通硅酸盐水泥（P.O42.5散装）': ('cement_po425', '水泥 P.O42.5散装', '吨'),
    '浮法平板玻璃（5/6mm）': ('glass_5_6', '浮法玻璃 5/6mm', '吨'),
    '多晶硅（致密料）': ('polysilicon_dense', '多晶硅 致密料', '千克'),
    '小麦（国标三等）': ('wheat_grade3', '小麦 国标三等', '吨'),
    '玉米（黄玉米二等）': ('corn_grade2', '玉米 黄玉米二等', '吨'),
    '豆粕（粗蛋白含量≥43%）': ('soymeal_43', '豆粕 ≥43%', '吨'),
    '尿素（中小颗粒）': ('urea_small', '尿素 中小颗粒', '吨')}


def parse_nbs(html, url, group):
    doc, body = document(html, url)
    title = compact(doc['title'])
    records = []
    if group == 'materialprices':
        found = re.search(r'(20\d{2})年(\d{1,2})月(上|中|下)旬', title)
        if not found:
            raise ValueError('Material observation period missing')
        y, m = map(int, found.groups()[:2])
        day = {'上': 10, '中': 20, '下': calendar.monthrange(y, m)[1]}[found[3]]
        date = dt.date(y, m, day).isoformat()
        for tr in body.select('tr'):
            c = cells(tr)
            if len(c) >= 3 and c[0] in MATERIALS and (value := number(c[2])) is not None:
                metric, label, unit = MATERIALS[c[0]]
                if c[1] != unit:
                    raise ValueError('Material specification/unit changed')
                records.append(row(metric, label, value, date, '元/' + unit, 'dekadal'))
    elif group == 'pmistructure':
        specs = [
            [('manufacturing', '制造业PMI'), ('production', '生产'), ('new_orders', '新订单'),
             ('raw_inventory', '原料库存'), ('employment', '制造业从业人员'), ('delivery', '供应商配送')],
            [('export_orders', '新出口订单'), ('imports', '进口'), ('purchases', '采购量'),
             ('input_prices', '购进价格'), ('output_prices', '出厂价格'), ('finished_inventory', '产成品库存'),
             ('backlogs', '在手订单'), ('expectations', '生产经营预期')]]
        # Only the first two MANUFACTURING tables; later service tables use
        # different populations despite having the same numeric column counts.
        for table, columns in zip(body.select('table')[:2], specs):
            for tr in table.select('tr'):
                c = cells(tr)
                match = re.fullmatch(r'(20\d{2})年(\d{1,2})月', c[0]) if c else None
                if match and len(c) == len(columns) + 1:
                    date = month_end(*match.groups())
                    for (metric, label), value in zip(columns, c[1:]):
                        if (value := number(value)) is not None:
                            records.append(row(metric, label, value, date, 'index'))
    elif group == 'coreprices':
        date = nbs_date(title)
        fields = {'其中：不包括食品和能源': ('core', '核心CPI'), '不包括食品和能源': ('core', '核心CPI'),
                  '其中：食品': ('food', '食品CPI'), '非食品': ('nonfood', '非食品CPI'),
                  '其中：消费品': ('goods', '消费品CPI'), '服务': ('services', '服务CPI')}
        for tr in body.select('tr'):
            c = cells(tr)
            if len(c) >= 3 and c[0] in fields:
                metric, label = fields[c[0]]
                for suffix, name, value in [('mom', '环比', c[1]), ('yoy', '同比', c[2])]:
                    if (value := number(value)) is not None:
                        records.append(row(metric + '_' + suffix, label + name, value, date, '%'))
    elif group == 'householdincome':
        date = nbs_date(title)
        fields = {'（一）全国居民人均可支配收入': ('income_ytd', '居民人均可支配收入（累计）'),
                  '（二）全国居民人均可支配收入中位数': ('median_ytd', '可支配收入中位数（累计）'),
                  '（三）全国居民人均消费支出': ('consumption_ytd', '人均消费支出（累计）'),
                  '工资性收入': ('wage_ytd', '工资性收入（累计）'),
                  '经营净收入': ('business_ytd', '经营净收入（累计）'),
                  '财产净收入': ('property_ytd', '财产净收入（累计）'),
                  '转移净收入': ('transfer_ytd', '转移净收入（累计）')}
        # Some older reports omit the parenthesized enumeration.
        for tr in body.select('table')[0].select('tr') if body.select('table') else []:
            c = cells(tr)
            key = next((key for key in fields if c and (c[0] == key or re.sub(r'^（.）', '', key) == c[0])), None)
            if key and len(c) >= 3 and (value := number(c[1])) is not None:
                metric, label = fields[key]
                records.append(row(metric, label, value, date, '元', 'quarterly'))
                growth = re.fullmatch(r'([+-]?[\d.]+)(?:[（(]([+-]?[\d.]+)[）)])?', c[2])
                if growth:
                    records.append(row(metric + '_yoy', label + '名义同比', float(growth[1]), date, '%', 'quarterly'))
                    if growth[2]:
                        records.append(row(metric + '_real_yoy', label + '实际同比', float(growth[2]), date, '%', 'quarterly'))
    elif group == 'capacity':
        date = nbs_date(title)
        fields = {'工业': ('total', '工业'), '制造业': ('manufacturing', '制造业'),
                  '非金属矿物制品业': ('nonmetal', '非金属矿物'), '黑色金属冶炼和压延加工业': ('steel', '钢铁'),
                  '汽车制造业': ('auto', '汽车'), '化学原料和化学制品制造业': ('chemical', '化工'),
                  '计算机、通信和其他电子设备制造业': ('electronics', '电子设备')}
        # First table is current quarter, the later table is past-quarter history.
        for tr in body.select('table')[0].select('tr') if body.select('table') else []:
            c = cells(tr)
            if c and c[0] in fields and len(c) >= 2 and (value := number(c[1])) is not None:
                metric, label = fields[c[0]]
                records.append(row(metric, label + '产能利用率', value, date, '%', 'quarterly'))
    result = release(group, url, doc['text'], records, '国家统计局', doc['publishedDate'])
    result['publishedAt'] = doc['publishedAt']
    # Duplicate mobile/desktop representations must agree, never silently win.
    unique = {}
    for r in records:
        key = (r['metric'], r['date'])
        if key in unique and unique[key] != r:
            raise ValueError('Conflicting NBS table representations')
        unique[key] = r
    result['records'] = list(unique.values())
    return result


WB_FIELDS = {
    'globalenergy': [('brent', '布伦特原油', 'Crude oil, Brent'), ('wti', 'WTI原油', 'Crude oil, WTI'),
                     ('gas_us', '美国天然气', 'Natural gas, US'), ('gas_europe', '欧洲天然气', 'Natural gas, Europe'),
                     ('coal_au', '澳洲煤炭', 'Coal, Australian')],
    'globalmetals': [('copper', '铜', 'Copper'), ('aluminum', '铝', 'Aluminum'), ('iron', '铁矿石', 'Iron ore, cfr spot'),
                     ('gold', '黄金', 'Gold'), ('silver', '白银', 'Silver')],
    'globalagri': [('wheat', '美国硬红冬小麦', 'Wheat, US HRW'), ('corn', '玉米', 'Maize'), ('soybeans', '大豆', 'Soybeans'),
                   ('soymeal', '豆粕', 'Soybean meal'), ('sugar', '国际食糖', 'Sugar, world'), ('palm', '棕榈油', 'Palm oil')],
    'globalfertilizer': [('urea', '尿素', 'Urea'), ('dap', '磷酸二铵', 'DAP'), ('tsp', '重过磷酸钙', 'TSP'),
                        ('phosphate', '磷矿石', 'Phosphate rock')]}
UNITS = {'($/bbl)': '美元/桶', '($/mt)': '美元/吨', '($/mmbtu)': '美元/MMBtu',
         '($/dmtu)': '美元/干吨度', '($/troy oz)': '美元/金衡盎司', '($/kg)': '美元/千克'}


def parse_worldbank(content, url, group):
    import pandas as pd
    frame = pd.read_excel(io.BytesIO(content), sheet_name='Monthly Prices', header=None)
    header = next((i for i, r in frame.iterrows() if 'Crude oil, Brent' in r.values), None)
    if header is None:
        raise ValueError('World Bank commodity header missing')
    updated = re.search(r'Updated on\s+([A-Za-z]+ \d{1,2}, \d{4})', str(frame.iloc[:header].values))
    published = dt.datetime.strptime(updated[1], '%B %d, %Y').date().isoformat() if updated else None
    names = [str(v).strip() for v in frame.iloc[header]]
    records = []
    for metric, label, column in WB_FIELDS[group]:
        pos = names.index(column)
        raw_unit = str(frame.iloc[header + 1, pos]).strip()
        if raw_unit not in UNITS:
            raise ValueError(f'Unknown World Bank unit: {raw_unit}')
        for _, r in frame.iloc[header + 2:].iterrows():
            date = re.fullmatch(r'(\d{4})M(\d{2})', str(r.iloc[0]))
            value = number(r.iloc[pos])
            if date and value is not None:
                records.append(row(metric, label + '（月均）', value, month_end(*date.groups()), UNITS[raw_unit]))
    return release(group, url + '#' + group, 'sha256:' + hashlib.sha256(content).hexdigest(), records,
                   '世界银行 Pink Sheet（月度基准价）', published)


def parse_sofr(data, url):
    records = []
    for r in data.get('refRates', []):
        if r.get('type') != 'SOFR':
            continue
        date = dt.date.fromisoformat(r['effectiveDate']).isoformat()
        for metric, label, field, unit in [('sofr', 'SOFR担保隔夜融资利率', 'percentRate', '%'),
                                          ('volume', 'SOFR成交量', 'volumeInBillions', '十亿美元')]:
            if (value := number(r.get(field))) is not None:
                records.append(row(metric, label, value, date, unit, 'daily'))
    return release('dollarfunding', url, json.dumps(data, sort_keys=True), records, '纽约联储 SOFR')


FOOD_FIELDS = {'农产品批发价格200指数': ('total', '农产品批发200'), '“菜篮子”产品批发价格指数': ('basket', '菜篮子'),
               '粮食价格指数': ('grains', '粮食'), '食用油价格指数': ('oils', '食用油'), '蔬菜价格指数': ('vegetables', '蔬菜'),
               '畜产品价格指数': ('livestock', '畜产品'), '水果价格指数': ('fruit', '水果'), '水产品价格指数': ('aquatic', '水产品')}


def parse_food(data, url):
    if not isinstance(data, list) or len(data) != 3 or len({len(x) for x in data}) != 1:
        raise ValueError('MOA aligned date/name/value arrays changed')
    records = []
    for date, name, value in zip(*data):
        if name not in FOOD_FIELDS or (value := number(value)) is None:
            continue
        date = dt.datetime.strptime(date, '%Y年%m月%d日').date().isoformat()
        metric, label = FOOD_FIELDS[name]
        records.append(row(metric, label + '批发价格指数', value, date, 'index', 'daily'))
    return release('foodprices', url, json.dumps(data, ensure_ascii=False), records,
                   '农业农村部（2026调整后样本；不混拼旧文字报告）')


def parse_repo(data, url):
    source = '中国外汇交易中心（截至来源时点，非全天最终值）'
    stamp = data.get('data', {}).get('showDateCN', '')
    observed = dt.datetime.strptime(stamp, '%Y-%m-%d %H:%M').replace(tzinfo=dt.timezone(dt.timedelta(hours=8)))
    records = []
    for r in data.get('records', []):
        code = r.get('productCode', '')
        if code in ('DR001', 'DR007', 'R001', 'R007') and (value := number(r.get('weightedRate'))) is not None:
            date = dt.datetime.strptime(r['date'], '%y-%m-%d').date()
            if date != observed.date():
                raise ValueError('Repo observation timestamp mismatch')
            records.append({**row(code.lower(), code + '加权利率', value, date.isoformat(), '%', 'daily'),
                            'observedAt': observed.isoformat(), 'observationStatus': 'intraday', 'sourceName': source})
    return release('reporates', url, json.dumps(data, ensure_ascii=False, sort_keys=True), records, source)


def parse_repo_history(text, url):
    source = '中国外汇交易中心（日度加权利率）'
    records = []
    for c in csv.reader(io.StringIO(text)):
        if len(c) < 9 or not re.fullmatch(r'20\d{2}-\d{2}-\d{2}', c[0]):
            continue
        for metric, label, pos in [('dr001', 'DR001加权利率', 6), ('dr007', 'DR007加权利率', 7)]:
            if (value := number(c[pos])) is not None:
                records.append({**row(metric, label, value, c[0], '%', 'daily'), 'sourceName': source})
    return release('reporates', url, text, records, source)


def parse_real_yields(text, url):
    records = []
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    for raw in reader:
        r = {key.upper(): value for key, value in raw.items()}
        date = dt.datetime.strptime(r['DATE'], '%m/%d/%Y').date().isoformat()
        for name, metric in [('5 YR', 'real_5y'), ('10 YR', 'real_10y'), ('30 YR', 'real_30y')]:
            if (value := number(r.get(name))) is not None:
                records.append(row(metric, f'美债{name}实际收益率', value, date, '%', 'daily'))
    return release('usrealrates', url, text, records, '美国财政部 TIPS实际收益率曲线')


def parse_eia(content, url, metric, label, unit, frequency):
    import pandas as pd
    frame = pd.read_excel(io.BytesIO(content), sheet_name='Data 1', header=None)
    records = []
    for _, r in frame.iterrows():
        date, value = r.iloc[0], number(r.iloc[1])
        if isinstance(date, (dt.datetime, pd.Timestamp)) and value is not None:
            records.append(row(metric, label, value, date.date().isoformat(), unit, frequency))
    return release('energyphysical', url, 'sha256:' + hashlib.sha256(content).hexdigest(), records,
                   '美国能源信息署 EIA')


class MarketObservationClient(OfficialMacroClient):
    hosts = OfficialMacroClient.hosts | {'www.worldbank.org', 'thedocs.worldbank.org', 'markets.newyorkfed.org',
             'zdscxx.moa.gov.cn', 'www.chinamoney.com.cn', 'www.eia.gov', 'home.treasury.gov'}

    def __init__(self, pages=3, since='1960-01-01'):
        super().__init__()
        self.pages, self.since, self.listings, self.workbook = pages, since, None, None
        self.history_errors = {}

    def get(self, url, binary=False):
        # The NBS sometimes serves an HTTP-200 JavaScript/security interstitial
        # after a burst. Back off instead of treating it as an empty publication
        # or repeatedly requesting every remaining historical article.
        for attempt in range(3):
            content = super().get(url, binary)
            if not binary and 'www.stats.gov.cn' in url and ('Please enable JavaScript' in content or
                    ('<noscript>' in content and '<title>' not in content)):
                if attempt == 2:
                    raise RuntimeError('NBS security interstitial; cooling down, prior data retained')
                time.sleep(10 * (attempt + 1))
                continue
            if 'www.stats.gov.cn' in url:
                time.sleep(.6)
            return content

    def nbs_links(self):
        if self.listings is None:
            self.listings = {}
            for page in range(self.pages):
                url = NBS if page == 0 else urljoin(NBS, f'index_{page}.html')
                try:
                    soup = BeautifulSoup(self.get(url), 'html.parser')
                except RuntimeError as exc:
                    if not self.listings:
                        raise
                    self.history_errors.setdefault('listing', []).append({'url': url, 'error': str(exc)[:160]})
                    break
                count = 0
                for a in soup.select('a[href]'):
                    text = compact(a.get_text('', strip=True))
                    link = urljoin(url, a['href'])
                    if re.search(r'/t\d{8}_\d+\.html$', link):
                        self.listings[link] = text if len(text) > len(self.listings.get(link, '')) else self.listings[link]
                        count += 1
                if not count:
                    raise ValueError(f'NBS archive listing empty at page {page}')
        return {**NBS_HISTORY_SEEDS, **self.listings}

    def collect(self, group, limit=8):
        patterns = {'pmistructure': r'^20\d{2}年.*中国采购经理指数运行情况$',
                    'materialprices': r'^20\d{2}年.*流通领域重要生产资料市场价格变动情况$',
                    'coreprices': r'^20\d{2}年.*居民消费价格',
                    'householdincome': r'^20\d{2}年.*居民收入和消费支出情况$',
                    'capacity': r'^20\d{2}年.*全国(?:规模以上)?工业产能利用率',
                    'industryprofit': r'^20\d{2}年.*全国规模以上工业企业利润'}
        if group in patterns:
            found = [(u, t) for u, t in self.nbs_links().items() if re.search(patterns[group], t)]
            if not found:
                raise ValueError('No matching official NBS releases')
            valid = 0
            # URL directory names differ between archived and current reports;
            # lexicographic URL order is NOT publication-date order.
            for url, _ in sorted(found, key=lambda item: re.search(r'/t(\d{8})_', item[0])[1], reverse=True)[:limit]:
                try:
                    content = self.get(url)
                    item = parse_profit(content, url) if group == 'industryprofit' else parse_nbs(content, url, group)
                    valid += 1
                    yield item
                except (ValueError, RuntimeError) as exc:
                    self.history_errors.setdefault(group, []).append({'url': url, 'error': str(exc)[:160]})
                    if 'security interstitial' in str(exc):
                        break
            if not valid:
                raise ValueError('No accepted NBS releases; failed pages retained in coverage audit')
        elif group in WB_FIELDS:
            if self.workbook is None:
                page = 'https://www.worldbank.org/en/research/commodity-markets'
                soup = BeautifulSoup(self.get(page), 'html.parser')
                links = [urljoin(page, a['href']) for a in soup.select('a[href]') if 'CMO-Historical-Data-Monthly.xlsx' in a['href']]
                if len(set(links)) != 1:
                    raise ValueError('World Bank historical workbook link changed')
                self.workbook = (links[0], self.get(links[0], True))
            url, content = self.workbook
            yield parse_worldbank(content, url, group)
        elif group == 'dollarfunding':
            url = 'https://markets.newyorkfed.org/api/rates/secured/sofr/search.json'
            since = max('2018-04-02', self.since)
            request = url + f'?startDate={since}&endDate={dt.date.today().isoformat()}'
            yield parse_sofr(json.loads(self.get(request)), url)
        elif group == 'foodprices':
            url = 'https://zdscxx.moa.gov.cn/nyb/200zs'
            yield parse_food(json.loads(self.get(url)), url)
        elif group == 'reporates':
            url = 'https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/currency/prr-chrt.csv'
            # Treat today's rolling quote as provisional, even if the chart
            # has already gained a row. The next day's history confirms it.
            today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
            history = parse_repo_history(self.get(url), url)
            history['records'] = [r for r in history['records'] if r['date'] < today]
            if history['records']:
                yield history
            url = 'https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/currency/prr-md.json'
            yield parse_repo(json.loads(self.get(url)), url)
        elif group == 'energyphysical':
            for code, metric, label, unit, frequency in [
                ('RWTCd', 'wti_spot', 'WTI库欣现货', '美元/桶', 'daily'),
                ('RBRTEd', 'brent_spot', '布伦特现货', '美元/桶', 'daily'),
                ('WCESTUS1w', 'crude_stock', '美国商业原油库存（不含SPR）', '千桶', 'weekly')]:
                url = f'https://www.eia.gov/dnav/pet/hist_xls/{code}.xls'
                yield parse_eia(self.get(url, True), url, metric, label, unit, frequency)
        elif group == 'usrealrates':
            manifest_url = 'https://home.treasury.gov/api/rates/manifest.json'
            manifest = json.loads(self.get(manifest_url))
            if not manifest.get('complete'):
                raise ValueError('Treasury manifest incomplete')
            # Official manifest advertises the new archives; do not guess old
            # Drupal endpoints or manufacture values when a year is absent.
            for artifact in manifest['artifacts']:
                path = artifact['path']
                if not ('par-real-yield-curve' in path and path.endswith('.csv')):
                    continue
                if not ('current-month' in path or re.search(r'rates-(?:2003-2023|202[4-9])\.csv$', path)):
                    continue
                url = urljoin(manifest_url, path)
                content = self.get(url, True)
                if hashlib.sha256(content).hexdigest() != artifact['sha256']:
                    raise ValueError('Treasury artifact checksum mismatch')
                yield parse_real_yields(content.decode('utf-8-sig'), url)
        else:
            raise ValueError('Unsupported observation group')

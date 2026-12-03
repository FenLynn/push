"""Auditable estate releases. No database, inferred zeros or synthetic history."""
import datetime as dt
import io
import math
import re
import statistics
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from core.macro_core_kv import MacroKVArchive
from core.macro_core_sources import OfficialMacroClient, document, month_end, row

GROUPS = {'realestate', 'estate_chengdu_price', 'estate_xian_price', 'estate_sales',
          'estate_supply', 'estate_funding', 'estate_credit', 'estate_land', 'estate_chengdu_transactions'}
NBS = 'https://www.stats.gov.cn/sj/zxfb/'
MOF = 'https://gks.mof.gov.cn/tongjishuju/'
PBC = 'https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/index.html'


class EstateKVArchive(MacroKVArchive):
    key, prefix, groups, domain = 'dashboard:estate-core:v1', 'estate:core:v1', GROUPS, 'estate'

    def should_replace(self, old, record, release):
        if old and release['group'] == 'estate_chengdu_transactions':
            # An intraday republication must never overwrite an official daily
            # observation. A later official release can settle the live snapshot.
            if old.get('quality') != record.get('quality'):
                return record.get('quality') == 'official'
            if record.get('quality') == 'secondary':
                return (old.get('observedAt') or '') <= record.get('observedAt', '')
        return super().should_replace(old, record, release)


def numeric(value):
    value = re.sub(r'\s|,', '', str(value))
    if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', value):
        raise ValueError('Missing or nonnumeric observation')
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('Nonfinite observation')
    return result


def report_date(title):
    year = re.search(r'(20\d{2})年', title)
    if not year:
        raise ValueError('Missing statistical year')
    month = re.search(r'年(?:1[—–－-])?(\d{1,2})月', title)
    if month:
        return month_end(year[1], month[1])
    for token, m in [('前三季度', 9), ('三季度', 9), ('第三季度', 9), ('上半年', 6),
                     ('二季度', 6), ('第二季度', 6), ('一季度', 3), ('第一季度', 3)]:
        if token in title:
            return month_end(year[1], m)
    return month_end(year[1], 12)


def release_doc(html, url):
    soup = BeautifulSoup(html, 'html.parser')
    title = soup.title.get_text(' ', strip=True) if soup.title else ''
    body = soup.select_one('#zoom, .TRS_Editor, .trs_editor_view, .TRS_UEDITOR')
    if not body:
        raise ValueError('Official article body missing')
    full = soup.get_text(' ', strip=True)
    match = re.search(r'(20\d{2})[-/](\d{2})[-/](\d{2})', full)
    published = '-'.join(match.groups()) if match else None
    return {'url': url, 'title': title, 'text': body.get_text(' ', strip=True),
            'publishedDate': published, 'publishedAt': None, 'schema': 'estate-official-v1'}, body


def parse_activity(html, url):
    doc, body = release_doc(html, url)
    date = report_date(doc['title'])
    specs = {
        '商品房销售面积': ('estate_sales', 'new_sales_ytd', '新房销售面积（累计）', '万平方米'),
        '商品房销售额': ('estate_sales', 'new_value_ytd', '新房销售额（累计）', '亿元'),
        '二手房交易网签面积': ('estate_sales', 'used_sales_ytd', '二手房网签面积（累计）', '万平方米'),
        '房屋新开工面积': ('estate_supply', 'starts_ytd', '新开工面积（累计）', '万平方米'),
        '房屋竣工面积': ('estate_supply', 'completions_ytd', '竣工面积（累计）', '万平方米'),
        '商品房待售面积': ('estate_supply', 'inventory', '期末待售面积', '万平方米'),
        '房地产开发企业本年到位资金': ('estate_funding', 'funds_ytd', '到位资金（累计）', '亿元'),
        '定金及预收款': ('estate_funding', 'deposits_ytd', '定金及预收款（累计）', '亿元'),
        '个人按揭贷款': ('estate_funding', 'mortgage_receipts_ytd', '房企收到按揭款（累计）', '亿元'),
    }
    groups = {}
    for tr in body.select('table tr'):
        cells = [re.sub(r'\s+', '', td.get_text('', strip=True)) for td in tr.find_all(['td', 'th'], recursive=False)]
        if len(cells) != 3:
            continue
        label = re.sub(r'[（(].*?[）)]', '', cells[0]).removeprefix('新建')
        if label == '房地产开发企业到位资金':
            label = '房地产开发企业本年到位资金'
        if label not in specs:
            continue
        group, metric, name, unit = specs[label]
        records = groups.setdefault(group, [])
        records.append(row(metric, name, numeric(cells[1]), date, unit))
        if re.fullmatch(r'[+-]?\d+(?:\.\d+)?', cells[2]):
            records.append(row(metric + '_yoy', name + '同比（可比口径）', numeric(cells[2]), date, '%'))
    expected = {'new_sales_ytd', 'new_value_ytd', 'starts_ytd', 'completions_ytd', 'inventory',
                'funds_ytd', 'deposits_ytd', 'mortgage_receipts_ytd'}
    if not expected.issubset({r['metric'] for records in groups.values() for r in records}):
        raise ValueError('Required national property table missing')
    for g, records in groups.items():
        yield {**doc, 'group': g, 'source': '国家统计局房地产月报（含住建部二手房网签）', 'records': records}


def parse_prices(html, url):
    doc, body = release_doc(html, url)
    date, tables = report_date(doc['title']), body.select('table')
    if len(tables) < 2:
        raise ValueError('70-city tables missing')
    result, cities = [], {}
    for table, kind in zip(tables[:2], ('new_house', 'second_house')):
        city_rows = {}
        for tr in table.select('tr'):
            cells = [re.sub(r'\s+', '', td.get_text('', strip=True)) for td in tr.find_all(['td', 'th'], recursive=False)]
            if len(cells) not in (3, 4, 5, 6, 8, 10):
                continue
            stride = 3 if len(cells) in (3, 6) else 5 if len(cells) in (5, 10) else 4
            for start in range(0, len(cells), stride):
                city, mom, yoy = cells[start:start + 3]
                if not re.fullmatch(r'[\u4e00-\u9fff]{2,5}', city) or city == '城市':
                    continue
                if city in city_rows:
                    raise ValueError('Duplicate city')
                city_rows[city] = (numeric(mom), numeric(yoy))
        if len(city_rows) != 70:
            raise ValueError(f'Incomplete 70-city sample: {len(city_rows)}')
        result += [row(kind + '_yoy', ('新房' if kind == 'new_house' else '二手房') + '同比中位数',
                       statistics.median(v[1] for v in city_rows.values()) - 100, date, '%', quality='derived'),
                   row(kind + '_rise_share', ('新房' if kind == 'new_house' else '二手房') + '环比上涨城市占比',
                       sum(v[0] > 100 for v in city_rows.values()) / 70 * 100, date, '%', quality='derived')]
        for city, slug in [('成都', 'chengdu'), ('西安', 'xian')]:
            prefix = 'new_home' if kind == 'new_house' else 'second_hand'
            for i, term in enumerate(('mom', 'yoy')):
                cities.setdefault(slug, []).append(row(prefix + '_' + term, city + prefix + term + '指数', city_rows[city][i], date, '指数'))
    yield {**doc, 'group': 'realestate', 'source': '国家统计局70城价格表（完整70城等权统计）', 'records': result}
    for slug, records in cities.items():
        yield {**doc, 'group': f'estate_{slug}_price', 'source': '国家统计局70城价格表', 'records': records}


def parse_land(html, url):
    doc, _ = release_doc(html, url)
    text, date = re.sub(r'\s+', '', doc['text']), report_date(doc['title'])
    match = re.search(r'国有土地使用权出让收入([\d,.]+)亿元(?:，|,)(?:(?:同比|比上年(?:同期)?)(增长|下降)([\d.]+)%|与去年同期持平)', text)
    if not match:
        raise ValueError('Land revenue and official growth missing')
    return {**doc, 'group': 'estate_land', 'source': '财政部政府性基金预算收入（累计现金收入）', 'records': [
        row('land_revenue_ytd', '土地出让收入（累计）', numeric(match[1]), date),
        row('land_revenue_yoy', '土地出让收入同比', numeric(match[3]) * (-1 if match[2] == '下降' else 1) if match[3] else 0, date, '%')]}


def parse_loans(html, url):
    doc, _ = release_doc(html, url)
    date, text = report_date(doc['title']), re.sub(r'\s+', '', doc['text'])
    records = []
    for label, metric in [('个人住房贷款', 'housing_balance'), ('房地产开发贷款', 'developer_balance')]:
        found = re.search(label + r'余额([\d,.]+)(万亿|亿)元(?:，|,)(?:同比|比上年)(增长|下降)([\d.]+)%', text)
        if not found:
            raise ValueError('Property loan stock missing')
        records += [row(metric, label + '余额', numeric(found[1]) * (10000 if found[2] == '万亿' else 1), date, frequency='quarterly'),
                    row(metric + '_yoy', label + '余额同比', numeric(found[4]) * (-1 if found[3] == '下降' else 1), date, '%', 'quarterly')]
    return {**doc, 'group': 'estate_credit', 'source': '中国人民银行贷款投向统计报告', 'records': records}


def parse_mortgage_pdf(content, url, title, published):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(content))
    date, values, evidence = report_date(title), [], ''
    # First pages contain the current-quarter interest-rate table, not annex histories.
    for page in reader.pages[:24]:
        text = page.extract_text() or ''
        normalized = re.sub(r'\s+', '', text)
        if '个人住房贷款加权平均利率' not in normalized:
            continue
        found = re.search(r'个人住房贷款加权平均利率([0-9]+\.[0-9]{2})(?:[-+0-9.]|$)', normalized)
        if found:
            values.append(float(found[1])); evidence = text
    if len(values) != 1 or not 0 < values[0] < 15:
        raise ValueError('Exact current mortgage rate table missing/ambiguous')
    return {'url': url, 'title': title, 'publishedDate': published, 'publishedAt': None, 'text': evidence,
            'schema': 'pbc-mortgage-rate-table-v1', 'source': '中国人民银行货币政策执行报告（季末月份新发放加权平均）',
            'group': 'estate_credit', 'records': [row('new_mortgage_rate', '新发放房贷利率（季末月）', values[0], date, '%', 'quarterly')]}


class EstateClient(OfficialMacroClient):
    hosts = OfficialMacroClient.hosts | {'gks.mof.gov.cn', 'blmp.cdzjryb.com'}

    def links(self, listing, pattern, pages, since):
        html = self.get(listing)
        trs = re.search(r'createPageHTML\((\d+),\s*0,\s*"index",\s*"(html?)"', html)
        pbc = re.search(r"jumpTo\(this,'\d+','1','([^']+%1[^']+)'", html)
        if not trs and not pbc:
            raise ValueError('Official listing pagination unavailable; keeping previous history')
        max_pages = min(pages, int(trs[1]) if trs else pages)
        seen = set()
        for n in range(max_pages):
            if n:
                url = urljoin(listing, f'index_{n}.{trs[2]}') if trs else urljoin(listing, pbc[1].replace('%1', str(n + 1))) if pbc else None
                if not url:
                    break
                html = self.get(url)
            soup = BeautifulSoup(html, 'html.parser')
            if len(soup.select('a[href]')) < 10:
                raise ValueError('Official listing returned incomplete HTML; keeping previous history')
            for a in soup.select('a[href]'):
                title = a.get('title') or a.get_text('', strip=True)
                if not re.search(pattern, title):
                    continue
                year = re.search(r'20\d{2}', title)
                if not year or int(year[0]) < since:
                    continue
                url = urljoin(listing, a['href'])
                if url not in seen:
                    seen.add(url)
                    yield title, url

    def collect(self, source, history=False):
        since = dt.date.today().year - 3
        if source == 'nbs':
            for title, url in self.links(NBS, r'^20\d{2}年.*(?:全国房地产|70个大中城市商品住宅销售价格变动情况)', 67 if history else 5, since):
                parser = parse_prices if '70个大中城市' in title else parse_activity
                try:
                    yield from parser(self.get(url), url)
                except ValueError as exc:
                    raise ValueError(f'{exc}: {url}') from None
        elif source == 'land':
            for title, url in self.links(MOF, r'^20\d{2}年.*财政收支情况$', 15 if history else 2, since):
                try:
                    yield parse_land(self.get(url), url)
                except ValueError as exc:
                    raise ValueError(f'{exc}: {url}') from None
        elif source == 'credit':
            for title, url in self.links(PBC, r'^20\d{2}年.*(?:金融机构贷款投向统计报告|中国货币政策执行报告)$', 125 if history else 6, since):
                html = self.get(url)
                if '贷款投向' in title:
                    yield parse_loans(html, url)
                else:
                    doc, body = release_doc(html, url)
                    pdfs = [urljoin(url, a['href']) for a in body.select('a[href]') if a['href'].lower().endswith('.pdf') and '货币政策执行报告' in a.get_text()]
                    if len(pdfs) != 1:
                        raise ValueError('PBC report PDF link changed')
                    yield parse_mortgage_pdf(self.get(pdfs[0], True), pdfs[0], title, doc['publishedDate'])
        elif source == 'chengdu':
            from core.chengdu_public import collect_chengdu
            releases, self.chengdu_channels = collect_chengdu(self.session)
            yield from releases

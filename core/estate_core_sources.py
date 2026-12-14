"""Auditable estate releases. No database, inferred zeros or synthetic history."""
import datetime as dt
import io
import json
import math
import re
import statistics
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from core.macro_core_kv import MacroKVArchive, digest
from core.macro_core_sources import OfficialMacroClient, document, month_end, row

GROUPS = {'realestate', 'estate_chengdu_price', 'estate_xian_price', 'estate_sales',
          'estate_supply', 'estate_funding', 'estate_credit', 'estate_land', 'estate_chengdu_transactions', 'estate_chengdu_land'}
NBS = 'https://www.stats.gov.cn/sj/zxfb/'
MOF = 'https://gks.mof.gov.cn/tongjishuju/'
PBC = 'https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/index.html'


class EstateKVArchive(MacroKVArchive):
    key, prefix, groups, domain = 'dashboard:estate-core:v1', 'estate:core:v1', GROUPS, 'estate'

    def read(self, key):
        cache = getattr(self, '_release_reads', None)
        if cache is not None and key in cache:
            return cache[key]
        return super().read(key)

    def ingest_price_batch(self, releases):
        """Batch only immutable release existence checks, never validation/writes.

        The ordinary ingest still verifies every observation and staged identity.
        Missing bulk entries are an error, not permission to overwrite a key.
        """
        if not releases or len(releases) > 24 or any(r['group'] not in
                {'realestate', 'estate_chengdu_price', 'estate_xian_price'} for r in releases):
            raise ValueError('Price batch outside explicit bounds')
        doc_ids, keys = [], []
        for release in releases:
            doc_id = digest({'url': release['url'], 'group': release['group']})[:24]
            fingerprint = digest({k: release.get(k) for k in
                ('group', 'url', 'publishedAt', 'publishedDate', 'text', 'records', 'schema')})
            prior = self.manifest['documents'].get(doc_id)
            version = (prior.get('versions', 1) if prior else 0) + 1
            doc_ids.append(doc_id)
            keys.append(f'{self.prefix}:release:{doc_id}:v{version}:{fingerprint}')
        # Repeated revisions of one document must see preceding ingest changes.
        if len(set(doc_ids)) != len(doc_ids) or not callable(getattr(self.kv, 'get_many', None)):
            for release in releases:
                self.ingest(release)
            return
        result = self.request('get_many', keys)
        values = result.get('values')
        if not result.get('success') or not isinstance(values, dict) or any(k not in values for k in keys):
            raise RuntimeError('Incomplete price staging preflight; previous archive retained')
        cache = {}
        for key in keys:
            raw = values[key]
            if raw is not None and not isinstance(raw, str):
                raise ValueError('Invalid staged price document')
            cache[key] = json.loads(raw) if raw is not None else None
            if cache[key] is not None and not isinstance(cache[key], dict):
                raise ValueError('Invalid staged price document')
        self._release_reads = cache
        try:
            for release in releases:
                self.ingest(release)
        finally:
            self._release_reads = None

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
    body = next((node for selector in ('#zoom', '.TRS_Editor', '.trs_editor_view', '.TRS_UEDITOR', '.TRS_PreAppend', '.detail-text-content .txt-content')
                 if (node := soup.select_one(selector))), None)
    if not body:
        raise ValueError('Official article body missing')
    if not re.search(r'20\d{2}年', title):
        heading = next((h.get_text(' ', strip=True) for h in soup.select('h1, h2')
                        if re.search(r'20\d{2}年', h.get_text())), None)
        if heading:
            title = heading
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
    from core.estate_price_history import price_releases
    doc, body = release_doc(html, url)
    yield from price_releases(doc, body, report_date(doc['title']), numeric)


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
        if source == 'prices':
            from core.estate_price_history import discover_price_articles
            articles = (discover_price_articles(self.session) if history else
                [(None, title, url) for title, url in self.links(NBS, r'^20\d{2}年.*70个大中城市.*住宅销售价格变动情况', 5, since)])
            errors = []
            for month, title, url in articles:
                try:
                    releases = list(parse_prices(self.get(url), url))
                    if month and (not any(r['date'][:7] == month for d in releases for r in d['records']) or
                                  any(r['date'][:7] > month for d in releases for r in d['records'])):
                        raise ValueError('NBS search/article statistical month mismatch')
                    yield from releases
                except (ValueError, RuntimeError) as exc:
                    errors.append(f'{month or title}: {exc} ({url})')
            if errors:
                self.history_errors['prices'] = errors
                raise ValueError(f'{len(errors)} price months retained/missing; first: {errors[0]}')
        elif source == 'nbs':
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
            releases, self.chengdu_channels = collect_chengdu(self.session, target_date=getattr(self, 'recovery_date', None))
            yield from releases

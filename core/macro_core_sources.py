"""Bounded collectors for official PBOC/NBS/SAFE publications only."""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import io
import re
import time
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

OMO = 'https://www.pbc.gov.cn/zhengcehuobisi/125207/125213/125431/125475/index.html'
CREDIT = 'https://www.pbc.gov.cn/diaochatongjisi/116219/116225/index.html'
PROFIT = 'https://www.stats.gov.cn/sj/zxfbhjd/'
FX_PAGES = [('settlement', 'https://www.safe.gov.cn/safe/2023/0215/22329.html'),
            ('payments', 'https://www.safe.gov.cn/safe/2018/0419/8806.html')]
HOSTS = {'www.pbc.gov.cn', 'www.stats.gov.cn', 'www.safe.gov.cn'}


def month_end(year, month):
    return dt.date(int(year), int(month), calendar.monthrange(int(year), int(month))[1]).isoformat()


def amount(text):
    found = re.search(r'([+-]?[\d,]+(?:\.\d+)?)\s*(万亿|亿)元', text)
    if not found:
        raise ValueError('Amount/unit missing')
    return float(found[1].replace(',', '')) * (10000 if found[2] == '万亿' else 1)


def signed_amount(text):
    found = re.search(r'(增加|减少)([\d,.]+)(万亿|亿)元', text)
    if not found:
        raise ValueError('Signed cumulative credit amount missing')
    return amount(found[2] + found[3] + '元') * (-1 if found[1] == '减少' else 1)


def period(title):
    year = re.search(r'(20\d{2})年', title)
    if not year:
        raise ValueError('Statistical year missing')
    month = re.search(r'年(?:1[—–－-])?(\d{1,2})月份?', title)
    if month:
        return month_end(year[1], month[1])
    for token, value in [('前三季度', 9), ('上半年', 6), ('一季度', 3), ('第一季度', 3), ('全年', 12)]:
        if token in title:
            return month_end(year[1], value)
    if re.search(r'年(?:金融统计|全国规模)', title):
        return month_end(year[1], 12)
    raise ValueError('Statistical month missing')


def document(html, url):
    soup = BeautifulSoup(html, 'html.parser')
    for node in soup(['script', 'style']):
        node.decompose()
    title = soup.title.get_text(' ', strip=True) if soup.title else ''
    body = soup.select_one('#zoom, .TRS_Editor, .trs_editor_view, .TRS_UEDITOR')
    if not body:
        raise ValueError('Official article body selector missing')
    text = body.get_text(' ', strip=True)
    full = soup.get_text(' ', strip=True)
    published = re.search(r'(20\d{2})[-/](\d{2})[-/](\d{2})\s+(\d{2}):(\d{2})(?::(\d{2}))?', full)
    date = '-'.join(published.groups()[:3]) if published else None
    stamp = f"{date}T{published[4]}:{published[5]}:{published[6] or '00'}+08:00" if published else None
    return {'url': url, 'title': title, 'text': text, 'publishedDate': date, 'publishedAt': stamp,
            'publicationPrecision': 'second' if published and published[6] else 'minute' if published else None,
            'schema': 'official-macro-v1'}, body


def row(metric, label, value, date, unit='亿元', frequency='monthly', quality='official'):
    return {'metric': metric, 'label': label, 'value': float(value), 'date': date, 'unit': unit,
            'frequency': frequency, 'quality': quality}


def parse_omo(html, url):
    release, body = document(html, url)
    text = re.sub(r'\s+', '', release['text'])
    date = re.search(r'(20\d{2})年(\d{1,2})月(\d{1,2})日', text)
    if not date or '逆回购操作' not in text:
        raise ValueError('Not a dated reverse-repo release')
    day = dt.date(*map(int, date.groups())).isoformat()
    records = []
    for tr in body.select('tr'):
        cells = [re.sub(r'\s+', '', td.get_text('', strip=True)) for td in tr.find_all(['td', 'th'], recursive=False)]
        if not cells or not re.fullmatch(r'隔夜|\d+天', cells[0]):
            continue
        days = 1 if cells[0] == '隔夜' else int(cells[0][:-1])
        if days not in (1, 7, 14, 28):
            raise ValueError('New repo tenor requires explicit schema review')
        rates = [float(m[1]) for cell in cells[1:] if (m := re.fullmatch(r'([\d.]+)%', cell))]
        amounts = [amount(cell) for cell in cells[1:] if re.search(r'[\d.]亿元', cell)]
        if len(rates) != 1 or not amounts:
            raise ValueError('OMO table fields changed')
        label = '隔夜' if days == 1 else f'{days}天'
        records += [row(f'repo_{days}d_amount', f'{label}逆回购操作量', amounts[-1], day, frequency='daily'),
                    row(f'repo_{days}d_rate', f'{label}逆回购操作利率', rates[0], day, '%', 'daily')]
    if not records:
        raise ValueError('No supported OMO table rows')
    # Only use an explicitly published maturity amount. Uncovered dates stay absent.
    maturity = re.search(r'(?:今日|当日)(?:有)?([\d,.]+)亿元逆回购到期', text)
    if maturity:
        records.append(row('repo_maturing', '公告明确的逆回购到期量', float(maturity[1].replace(',', '')), day, frequency='daily'))
    return {**release, 'group': 'policyfunds', 'source': '中国人民银行公开市场公告', 'records': records}


def parse_credit(html, url):
    release, _ = document(html, url)
    date, text = period(release['title']), re.sub(r'\s+', '', release['text'])
    households = re.search(r'住户(?:部门)?贷款(.*?)(?:企[（(]事[）)]业单位贷款|非金融企业)', text)
    enterprises = re.search(r'(?:企[（(]事[）)]业单位|非金融企业(?:及机关团体)?)贷款(.*?)(?:非银行业金融机构贷款|\d+月末|六、)', text)
    if not households or not enterprises:
        raise ValueError('Credit department sections missing')
    # Older reports use single-month departmental flows; do not label them YTD.
    flow_periods = list(re.finditer(r'(前[一二三四五六七八九十\d]+个月|1[—–－-]\d{1,2}月份?|前三季度|上半年|第一季度|一季度|全年|当月|\d{1,2}月份?)人民币贷款(?:增加|减少)', text[:households.start()]))
    if not flow_periods:
        raise ValueError('Credit cumulative/monthly basis not explicit')
    basis = flow_periods[-1][1]
    if basis == '当月' or (re.fullmatch(r'\d{1,2}月份?', basis) and not basis.startswith('1月')):
        raise ValueError('Monthly credit flow is not year-to-date; retained separately at source')
    records = []
    for prefix, label, segment in [('household', '住户', households[1]), ('enterprise', '企业', enterprises[1])]:
        for term, name in [('short', '短期'), ('long', '中长期')]:
            found = re.search(name + r'贷款((?:增加|减少)[\d,.]+(?:万亿|亿)元)', segment)
            if not found:
                raise ValueError('Required credit tenor missing')
            records.append(row(f'{prefix}_{term}_ytd', f'{label}{name}贷款（年内新增）', signed_amount(found[1]), date))
    bill = re.search(r'票据融资((?:增加|减少)[\d,.]+(?:万亿|亿)元)', enterprises[1])
    if bill:
        records.append(row('paper_ytd', '票据融资（年内新增）', signed_amount(bill[1]), date))
    for metric, name in [('government_bond_ytd', '政府债券'), ('corporate_bond_ytd', '企业债券')]:
        found = re.search(name + r'净融资([\d,.]+(?:万亿|亿)元)', text)
        if found:
            records.append(row(metric, f'{name}净融资（年内累计）', amount(found[1]), date))
    return {**release, 'group': 'creditstructure', 'source': '中国人民银行金融统计数据报告',
            'schema': 'official-credit-ytd-v2', 'basis': 'year-to-date', 'records': records}


def parse_profit(html, url):
    release, _ = document(html, url)
    date, text = period(release['title']), re.sub(r'\s+', '', release['text'])
    specs = [
        ('profit_ytd', '工业利润总额（年内累计）', r'规模以上工业企业实现利润总额([\d,.]+(?:万亿|亿)元)', '亿元'),
        ('margin', '工业企业营业收入利润率', r'营业收入利润率为([\d.]+)%', '%'),
        ('inventory', '产成品存货', r'产成品存货([\d,.]+(?:万亿|亿)元)', '亿元'),
        ('receivables', '应收账款', r'应收账款([\d,.]+(?:万亿|亿)元)', '亿元'),
        ('inventory_days', '产成品存货周转天数', r'产成品存货周转天数为([\d.]+)天', '天'),
        ('receivable_days', '应收账款平均回收期', r'应收账款平均回收期为([\d.]+)天', '天')]
    records = []
    for metric, label, pattern, unit in specs:
        found = re.search(pattern, text)
        if not found:
            if metric == 'profit_ytd':
                raise ValueError('Required industrial profit total missing')
            continue  # Earlier releases did not publish every modern field.
        records.append(row(metric, label, amount(found[1]) if unit == '亿元' else float(found[1]), date, unit))
    growth = re.search(r'规模以上工业企业实现利润总额[\d,.]+(?:万亿|亿)元，同比(增长|下降)([\d.]+)%', text)
    if growth:
        records.append(row('profit_yoy', '工业利润累计同比（可比口径）', float(growth[2]) * (-1 if growth[1] == '下降' else 1), date, '%'))
    return {**release, 'group': 'industryprofit', 'source': '国家统计局工业企业财务发布', 'records': records}


def parse_safe_workbook(content, kind, url, published_date):
    import pandas as pd
    book = pd.ExcelFile(io.BytesIO(content))
    sheets = [name for name in book.sheet_names if '人民币' in name and '月度' in name]
    if len(sheets) != 1:
        raise ValueError('SAFE monthly RMB sheet changed')
    frame = book.parse(sheets[0], header=None)
    header_text = ''.join(str(x) for x in frame.iloc[:4].values.flat)
    if '亿元人民币' not in header_text:
        raise ValueError('SAFE workbook unit changed')
    labels = frame.iloc[:, 0].astype(str).str.replace(r'\s+', '', regex=True)
    label_a, label_b = ('一、结汇', '二、售汇') if kind == 'settlement' else ('一、收入', '二、支出')
    found_a, found_b = labels[labels == label_a].index, labels[labels == label_b].index
    header = labels[labels == '项目'].index
    if len(found_a) != 1 or len(found_b) != 1 or len(header) != 1:
        raise ValueError('SAFE total rows missing/duplicated')
    records = []
    for col in range(1, frame.shape[1]):
        value = frame.iloc[header[0], col]
        if pd.isna(value):
            continue
        if isinstance(value, (int, float)):
            stamp = dt.datetime(1899, 12, 30) + dt.timedelta(days=float(value))
        else:
            stamp = pd.to_datetime(value, errors='coerce')
        if pd.isna(stamp) or not 2000 <= stamp.year <= dt.date.today().year:
            continue
        date = month_end(stamp.year, stamp.month)
        a, b = frame.iloc[found_a[0], col], frame.iloc[found_b[0], col]
        if pd.isna(a) or pd.isna(b):
            continue
        prefix = 'settlement' if kind == 'settlement' else 'crossborder'
        la, lb = ('银行结汇', '银行售汇') if kind == 'settlement' else ('代客涉外收入', '代客对外付款')
        records += [row(prefix + '_in', la, float(a), date), row(prefix + '_out', lb, float(b), date),
                    row(prefix + '_balance', '银行结售汇差额' if kind == 'settlement' else '代客涉外收付款差额', float(a) - float(b), date, quality='derived')]
    dates = [r['date'] for r in records if r['metric'].endswith('_in')]
    if not dates or len(dates) != len(set(dates)):
        raise ValueError('SAFE monthly date header invalid/duplicated')
    return {'group': 'fxflows', 'source': '国家外汇管理局人民币计价月度时间序列', 'url': url,
            'title': sheets[0], 'text': '官方月度工作簿 SHA256=' + hashlib.sha256(content).hexdigest(),
            'publishedDate': published_date, 'publishedAt': None, 'publicationPrecision': 'day',
            'schema': 'safe-rmb-monthly-workbook-v1', 'records': records}


class OfficialMacroClient:
    hosts = HOSTS
    def __init__(self, pages=1):
        self.pages = max(1, min(120, int(pages)))
        self.history_errors = {}
        self.session = requests.Session()
        # Official public endpoints do not need the machine's private proxy.
        # Keep this scoped to this session; never rewrite the user's environment.
        self.session.trust_env = False
        self.session.headers['User-Agent'] = 'Mozilla/5.0'

    def get(self, url, binary=False):
        if urlparse(url).hostname not in self.hosts:
            raise ValueError('Non-official host rejected')
        time.sleep(.15)
        for attempt in range(2):
            try:
                response = self.session.get(url, timeout=20)
                response.raise_for_status()
                break
            except requests.RequestException as exc:
                if attempt:
                    status = getattr(getattr(exc, 'response', None), 'status_code', None)
                    raise RuntimeError(f'official_source_unavailable ({urlparse(url).hostname}, HTTP {status or "transport"})') from None
                time.sleep(1)
        if urlparse(response.url).hostname not in self.hosts:
            raise ValueError('Unexpected redirect host')
        if binary:
            return response.content
        try:
            return response.content.decode('utf-8-sig')
        except UnicodeDecodeError:
            return response.content.decode('gb18030')

    def collect(self, source, limit=8):
        if source == 'fxflows':
            for kind, page in FX_PAGES:
                html = self.get(page)
                soup = BeautifulSoup(html, 'html.parser')
                links = [urljoin(page, a['href']) for a in soup.select('a[href]') if '数据时间序列' in a.get_text()]
                if len(links) != 1:
                    raise ValueError('SAFE workbook link missing/duplicated')
                published = re.search(r'/file/(20\d{2})(\d{2})(\d{2})/', links[0])
                date = '-'.join(published.groups()) if published else None
                yield parse_safe_workbook(self.get(links[0], True), kind, links[0], date)
            return
        listing, pattern, parser = {
            'policyfunds': (OMO, r'^公开市场业务交易公告.*20\d{2}', parse_omo),
            'creditstructure': (CREDIT, r'^20\d{2}年.*金融统计数据报告$', parse_credit),
            'industryprofit': (PROFIT, r'^20\d{2}年.*全国规模以上工业企业利润', parse_profit)
        }[source]
        links, page_url, visited = [], listing, set()
        for _ in range(self.pages):
            if page_url in visited:
                break
            visited.add(page_url)
            try:
                soup = BeautifulSoup(self.get(page_url), 'html.parser')
            except RuntimeError as exc:
                self.history_errors.setdefault(source, []).append({'url': page_url, 'error': str(exc)[:160]})
                break
            links += [urljoin(page_url, a['href']) for a in soup.select('a[href]') if re.search(pattern, a.get_text('', strip=True))]
            links = list(dict.fromkeys(links))
            if len(links) >= limit:
                break
            # PBOC uses a literal next-page URL in tagname/onclick, not href.
            # Parse the published link; never execute site scripts or guess pages.
            next_page = next((a for a in soup.select('a') if a.get_text('', strip=True) in ('下一页', '下页')), None)
            target = next_page.get('href') or next_page.get('tagname') if next_page else None
            if not target or not str(target).startswith('/'):
                break
            page_url = urljoin(page_url, target)
        links = links[:max(1, min(1000, limit))]
        if not links:
            raise ValueError('Official release listing changed or empty')
        for url in links:
            try:
                html = self.get(url)
                if source == 'policyfunds':
                    body = document(html, url)[0]['text']
                    # The same list carries Hong Kong bill tenders; never sum in.
                    if '央行票据' in body and '逆回购操作' not in body:
                        continue
                yield parser(html, url)
            except (ValueError, RuntimeError) as exc:
                self.history_errors.setdefault(source, []).append({'url': url, 'error': str(exc)[:160]})

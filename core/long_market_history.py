"""Recover source-native daily histories without the legacy DB/plot collectors.

Secondary market-data transports are labelled as such. Missing cells/dates stay
absent: notably, SHIBOR tenors are never forward-filled to one another's dates.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
from urllib.parse import urlencode, urljoin, urlparse

from bs4 import BeautifulSoup
from core.macro_core_sources import OfficialMacroClient, row
from core.market_observation_sources import number, release

GROUPS = ['shibor', 'bond', 'crossborder', 'forex', 'sugar']
EM = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
BOND = 'https://datacenter.eastmoney.com/api/data/get'
SUGAR = 'https://www.msweet.com.cn/eportal/ui?struts.portlet.action=%2Fportlet%2Fprice%21getSTZSJson.action&moduleId=cb752447cfe24b44b18c7a7e9abab048'
SAFE = 'https://www.safe.gov.cn/safe/2020/1218/17833.html'


def day(value):
    return dt.date.fromisoformat(str(value)[:10]).isoformat()


def parse_shibor(values, metric, label):
    return [row(metric, label, value, day(r['REPORT_DATE']), '%', 'daily', 'secondary')
            for r in values if (value := number(r.get('IR_RATE'))) is not None]


def parse_bonds(values, group):
    records = []
    for r in values:
        date = day(r['SOLAR_DATE'])
        cn10, cn2, us10 = (number(r.get(k)) for k in ['EMM00166466', 'EMM00588704', 'EMG00001310'])
        fields = [('y10', '中国国债10年收益率', cn10), ('y2', '中国国债2年收益率', cn2)] if group == 'bond' else [
            ('cn_10y', '中国国债10年收益率', cn10), ('us_10y', '美国国债10年收益率', us10)]
        for metric, label, value in fields:
            if value is not None:
                records.append(row(metric, label, value, date, '%', 'daily', 'secondary'))
        # A difference on the same observed day is explicit arithmetic, not an
        # estimated observation. Never subtract a carried-forward yield.
        a, b = (cn10, cn2) if group == 'bond' else (us10, cn10)
        if a is not None and b is not None:
            records.append(row('spread', '国债10年减2年利差' if group == 'bond' else '美债减中债10年利差',
                (a - b) * (100 if group == 'bond' else 1), date, 'bp' if group == 'bond' else '百分点', 'daily', 'derived'))
    return records


def parse_sugar(data):
    dates, values = data.get('category'), data.get('data')
    if (not isinstance(dates, list) or not isinstance(values, dict)
            or not {'综合价格', '现货价格'}.issubset(values)
            or any(len(values[k]) != len(dates) for k in ['综合价格', '现货价格'])):
        raise ValueError('Sugar history date/value alignment changed')
    records = []
    for i, date in enumerate(dates):
        for field, metric, label in [('综合价格', 'price', '中国食糖综合价格'), ('现货价格', 'spot_price', '中国食糖现货价格')]:
            if (value := number(values[field][i])) is not None and value > 0:
                records.append(row(metric, label, value, day(date), '元/吨', 'daily', 'industry'))
    return records


def parse_forex_frame(frame):
    import pandas as pd
    if not {'日期', '美元', '欧元', '日元', '英镑'}.issubset(frame.columns):
        raise ValueError('SAFE exchange-rate workbook columns changed')
    records = []
    for _, r in frame.iterrows():
        stamp = pd.to_datetime(r['日期'], errors='coerce')
        if pd.isna(stamp):
            continue
        for field, metric, label in [('美元', 'usd', '美元兑人民币'), ('欧元', 'eur', '欧元兑人民币'),
                                     ('英镑', 'gbp', '英镑兑人民币'), ('日元', 'jpy', '100日元兑人民币')]:
            if (value := number(r[field])) is not None:
                # SAFE quotes CNY per 100 foreign units. Match the existing
                # display unit for USD/EUR/GBP; JPY explicitly remains per 100.
                records.append(row(metric, label, value if metric == 'jpy' else value / 100,
                                   stamp.date().isoformat(), 'CNY', 'daily', 'official'))
    return records


class LongMarketHistoryClient(OfficialMacroClient):
    hosts = OfficialMacroClient.hosts | {'datacenter-web.eastmoney.com', 'datacenter.eastmoney.com', 'www.msweet.com.cn'}

    def __init__(self):
        super().__init__()
        self.bonds = None

    def pages_data(self, url, params, legacy=False):
        records, expected = [], None
        for page in range(1, 201):
            paging = {'p': page, 'pageNo': page, 'pageNum': page} if legacy else {'pageNumber': page}
            data = json.loads(self.get(url + '?' + urlencode({**params, **paging})))
            result = data.get('result')
            if not isinstance(result, dict) or not isinstance(result.get('data'), list):
                raise ValueError('Market history page failed; not marked complete')
            total = int(result.get('pages') or 0)
            if not 1 <= total <= 200 or (expected is not None and total != expected):
                raise ValueError('Market history pagination changed during fetch')
            expected = total
            records.extend(result['data'])
            if page == total:
                return records
        raise ValueError('Market history exceeds explicit page bound')

    def collect(self, group, limit=8):
        if group == 'shibor':
            for code, metric, label in [('001', 'on', 'SHIBOR隔夜'), ('203', 'm3', 'SHIBOR3个月'), ('301', 'y1', 'SHIBOR1年')]:
                params = {'reportName': 'RPT_IMP_INTRESTRATEN', 'columns': 'REPORT_DATE,IR_RATE',
                    'filter': f'(MARKET_CODE="001")(CURRENCY_CODE="CNY")(INDICATOR_ID="{code}")',
                    'pageSize': 500, 'sortTypes': -1, 'sortColumns': 'REPORT_DATE', 'source': 'WEB', 'client': 'WEB'}
                data = self.pages_data(EM, params)
                url = EM + '?' + urlencode({k: params[k] for k in ['reportName', 'filter']})
                yield release(group, url, 'SHA256=' + hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(),
                    parse_shibor(data, metric, label), '东方财富公开转引SHIBOR（不前向填充）', schema='native-market-history-v1')
        elif group in ('bond', 'crossborder'):
            if self.bonds is None:
                self.bonds = self.pages_data(BOND, {'type': 'RPTA_WEB_TREASURYYIELD', 'sty': 'ALL', 'st': 'SOLAR_DATE', 'sr': -1, 'ps': 500}, True)
            yield release(group, BOND + '?type=RPTA_WEB_TREASURYYIELD#' + group,
                'SHA256=' + hashlib.sha256(json.dumps(self.bonds, sort_keys=True).encode()).hexdigest(),
                parse_bonds(self.bonds, group), '东方财富公开转引国债收益率（原始日度）', schema='native-market-history-v1')
        elif group == 'sugar':
            text = self.get(SUGAR)
            yield release(group, SUGAR, 'SHA256=' + hashlib.sha256(text.encode()).hexdigest(),
                          parse_sugar(json.loads(text)), '中国食糖网（固定口径现货与综合价）', schema='native-market-history-v1')
        elif group == 'forex':
            import pandas as pd
            html = self.get(SAFE); soup = BeautifulSoup(html, 'html.parser')
            candidates = [urljoin(SAFE, a['href']) for a in soup.select('a[href]')
                          if '人民币汇率' in a.get_text() and a['href'].lower().endswith(('.xls', '.xlsx'))]
            if len(set(candidates)) != 1:
                raise ValueError('SAFE historical workbook link missing/ambiguous')
            url = candidates[0]; content = self.get(url, True)
            history = pd.read_excel(io.BytesIO(content))
            first = (pd.to_datetime(history['日期']).max().date() + dt.timedelta(days=1)).isoformat()
            current_url = 'https://www.safe.gov.cn/AppStructured/hlw/RMBQuery.do'
            current = self.session.post(current_url, data={'startDate': first,
                'endDate': dt.date.today().isoformat(), 'queryYN': 'true'}, timeout=45)
            current.raise_for_status()
            if urlparse(current.url).hostname != 'www.safe.gov.cn':
                raise ValueError('Unexpected SAFE history redirect')
            current.encoding = 'utf-8'
            tables = pd.read_html(io.StringIO(current.text), flavor='lxml')
            recent = next((frame for frame in reversed(tables) if '日期' in frame.columns), None)
            if recent is None or recent.empty:
                raise ValueError('SAFE recent continuation missing; do not replace newer quotes with an old workbook')
            records = [{**r, 'sourceUrl': url} for r in parse_forex_frame(history)]
            records += [{**r, 'sourceUrl': current_url} for r in parse_forex_frame(recent)]
            yield release(group, SAFE, 'workbook SHA256=' + hashlib.sha256(content).hexdigest()
                + '; continuation SHA256=' + hashlib.sha256(current.content).hexdigest(),
                records, '国家外汇管理局历史及当期人民币中间价（100外币报价换算）', schema='native-market-history-v1')
        else:
            raise ValueError('Unsupported native history group')

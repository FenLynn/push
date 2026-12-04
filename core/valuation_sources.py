"""Public native daily valuations. Exact source identity; no synthetic days."""
import datetime as dt
import io
import math
import time

import pandas as pd
import requests

EM = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
CSI = 'https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/indicator/'
METRICS = {
    'pe_ttm': {'label': '滚动PE', 'unit': '倍'}, 'pe_lyr': {'label': '静态PE', 'unit': '倍'},
    'pb': {'label': 'PB', 'unit': '倍'}, 'ps_ttm': {'label': '滚动PS', 'unit': '倍'},
    'pe_total': {'label': '官方PE1（总股本）', 'unit': '倍'},
    'pe_calculation': {'label': '官方PE2（计算用股本）', 'unit': '倍'},
    'yield_total': {'label': '官方股息率1', 'unit': '%'}, 'yield_calculation': {'label': '官方股息率2', 'unit': '%'},
    'weighted_pe': {'label': '滚动整体PE', 'unit': '倍'}, 'median_pe': {'label': '滚动PE中位数', 'unit': '倍'}
}
CSI_CODES = {
    '000300': ('沪深300', 'sh000300'), '000016': ('上证50', 'sh000016'),
    '000688': ('科创50', 'sh000688'), '000905': ('中证500', 'sh000905'), '000852': ('中证1000', 'sh000852'),
    '000932': ('800消费', 'csi000932'), '000991': ('全指医药', 'csi000991'), '000952': ('300地产', 'csi000952'),
    '399967': ('中证军工', 'csi399967'), '931152': ('CS创新药', 'csi931152'),
    '931151': ('光伏产业', 'csi931151'), '399808': ('中证新能', 'csi399808'), '930707': ('中证畜牧', 'csi930707')
}
FOCUS = {'016165': '白酒', '016147': '猪肉相关', '016024': '医药', '016081': '医药', '016085': '医药',
    '016082': '医药', '016047': '医药', '016083': '医药', '016017': '房地产', '016086': '房地产',
    '016072': '光伏', '016074': '新能源', '016073': '新能源', '016027': '证券',
    '016117': '军工', '016118': '军工', '016119': '军工', '016120': '军工', '016121': '军工',
    '016168': '消费', '016169': '消费', '016170': '消费', '016127': '消费', '016029': '金融'}


def finite(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


def parse_industries(values):
    objects, rows = {}, []
    fields = {'PE_TTM': 'pe_ttm', 'PE_LAR': 'pe_lyr', 'PB_MRQ': 'pb', 'PS_TTM': 'ps_ttm'}
    for item in values:
        code = str(item['BOARD_CODE']); date = str(item['TRADE_DATE'])[:10]
        dt.date.fromisoformat(date)
        meta = {'label': str(item['BOARD_NAME']), 'kind': 'industry', 'frequency': 'daily',
            'metrics': {v: METRICS[v] for v in fields.values()}, 'provider': '东方财富Choice',
            'sourceUrl': EM + '?reportName=RPT_VALUEINDUSTRY_DET&BOARD_CODE=' + code,
            'definition': '来源行业估值统计；不与申万指数、主题ETF或其他分类拼接。',
            'focus': FOCUS.get(code, '')}
        if code == '016147':
            meta['definition'] += '养殖业含生猪等，不是纯猪肉指数。'
        if code in objects and objects[code] != meta:
            raise ValueError('Industry code/name/definition changed inside source batch')
        objects[code] = meta
        rows.append({'code': code, 'date': date, 'values': {v: finite(item.get(k)) for k, v in fields.items()}})
    return objects, rows


def parse_csi(content, code):
    expected, symbol = CSI_CODES[code]
    frame = pd.read_excel(io.BytesIO(content))
    required = ['日期Date', '指数代码Index Code', '指数中文简称Index Chinese Name',
        '市盈率1（总股本）P/E1', '市盈率2（计算用股本）P/E2', '股息率1（总股本）D/P1', '股息率2（计算用股本）D/P2']
    if not set(required) <= set(frame.columns):
        raise ValueError('Official valuation file column contract changed')
    fields = dict(zip(required[3:], ['pe_total', 'pe_calculation', 'yield_total', 'yield_calculation']))
    rows = []
    for item in frame.to_dict('records'):
        if str(item[required[1]]).removesuffix('.0').zfill(6) != code or item[required[2]] != expected:
            raise ValueError('Official index identity does not match requested code/name')
        date = dt.datetime.strptime(str(item[required[0]]).removesuffix('.0'), '%Y%m%d').date().isoformat()
        rows.append({'code': code, 'date': date, 'values': {metric: finite(item.get(field)) for field, metric in fields.items()}})
    if not rows or len({r['date'] for r in rows}) != len(rows):
        raise ValueError('Official valuation file empty/duplicated')
    kind = 'core' if symbol.startswith('sh') else 'theme'
    meta = {'label': expected, 'symbol': symbol, 'kind': kind, 'frequency': 'daily',
        'metrics': {v: METRICS[v] for v in fields.values()}, 'provider': '中证指数官网',
        'sourceUrl': CSI + code + 'indicator.xls',
        'definition': '官方PE1/PE2及股息率1/2，分别保留股本口径；不改名为其他供应商的TTM估值。',
        'focus': {'931152': '创新药', '931151': '光伏', '399808': '新能源', '930707': '猪肉相关',
                  '000991': '医药', '000952': '房地产', '399967': '军工', '000932': '消费'}.get(code, '')}
    return {code: meta}, rows


class ValuationClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers['User-Agent'] = 'Mozilla/5.0'

    def get(self, url, **kwargs):
        last = None
        for attempt in range(3):
            try:
                result = self.session.get(url, timeout=40, **kwargs)
                result.raise_for_status()
                return result
            except requests.RequestException as exc:
                last = exc
                if getattr(exc.response, 'status_code', 0) in (401, 403, 404):
                    break
                if attempt < 2:
                    time.sleep(1 + attempt * 2)
        raise RuntimeError(str(last))

    def industries(self, start, end):
        # Narrow one year at a time: count/page completeness is validated before
        # yielding. In routine runs start is the last archive date minus 14 days.
        for year in range(int(start[:4]), int(end[:4]) + 1):
            a, b = max(start, f'{year}-01-01'), min(end, f'{year}-12-31')
            params = {'reportName': 'RPT_VALUEINDUSTRY_DET', 'columns': 'BOARD_NAME,BOARD_CODE,TRADE_DATE,PE_TTM,PE_LAR,PB_MRQ,PS_TTM',
                'filter': f"(TRADE_DATE>='{a}')(TRADE_DATE<='{b}')", 'pageSize': 5000, 'pageNumber': 1,
                'sortColumns': 'TRADE_DATE,BOARD_CODE', 'sortTypes': '1,1'}
            first = self.get(EM, params=params).json()
            if first.get('success') is not True or not first.get('result'):
                raise ValueError('Industry valuation source rejected query')
            result = first['result']; rows = result['data'] or []
            if result['pages'] > 100:
                raise ValueError('Unexpected industry pagination size')
            for page in range(2, result['pages'] + 1):
                time.sleep(.3)
                payload = self.get(EM, params={**params, 'pageNumber': page}).json()
                part = payload.get('result') or {}
                if payload.get('success') is not True or part.get('count') != result['count']:
                    raise ValueError('Industry page count changed during read')
                rows += part.get('data') or []
            if len(rows) != result['count'] or len({(r['BOARD_CODE'], r['TRADE_DATE']) for r in rows}) != len(rows):
                raise ValueError('Industry history truncated or duplicated')
            if any(not a <= r['TRADE_DATE'][:10] <= b for r in rows):
                raise ValueError('Industry query ignored date bounds')
            if rows:
                yield parse_industries(rows)

    def csi(self, code):
        return parse_csi(self.get(CSI + code + 'indicator.xls').content, code)

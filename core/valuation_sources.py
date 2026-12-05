"""Public native daily valuations. Exact source identity; no synthetic days."""
import datetime as dt
import io
import math
import time

import pandas as pd
import requests

EM = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
CSI = 'https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/indicator/'
CSI_HISTORY = 'https://www.csindex.com.cn/csindex-home/perf/index-perf'
FUNDDB_HISTORY = 'https://ai2.jiucaishuo.com/api/index-valuation/history'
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
CSI_HISTORY_CODES = {**CSI_CODES, '000001': ('上证指数', 'sh000001')}
# 300地产 is not present in this provider's public index catalog. Do not
# substitute another real-estate index or manufacture an empty successful series.
FUNDDB_CODES = {k: v for k, v in {**CSI_HISTORY_CODES, '399006': ('创业板指', 'sz399006')}.items() if k != '000952'}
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
        'metrics': {v: METRICS[v] for v in fields.values()}, 'provider': '中证官网PE1/PE2近期',
        'sourceUrl': CSI + code + 'indicator.xls',
        'definition': '官方PE1/PE2及股息率1/2，分别保留股本口径；不改名为其他供应商的TTM估值。',
        'focus': {'931152': '创新药', '931151': '光伏', '399808': '新能源', '930707': '猪肉相关',
                  '000991': '医药', '000952': '房地产', '399967': '军工', '000932': '消费'}.get(code, '')}
    return {code: meta}, rows


def parse_csi_history(payload, code, start, end, trading_dates):
    """The official chart calls `peg` PETTM, NOT PEG or PE1/PE2.

    Its API can insert a non-trading query-start anchor (and contains a stray
    2018-06-18 holiday row). Only independently verified exchange sessions enter
    the archive. We never create a missing session or backfill a null PE.
    """
    if str(payload.get('code')) != '200' or not isinstance(payload.get('data'), list):
        raise ValueError('Official historical valuation response contract changed')
    expected, symbol = CSI_HISTORY_CODES[code]
    rows, seen = [], set()
    for item in payload['data']:
        if str(item.get('indexCode')) != code or item.get('indexNameCn') != expected or 'peg' not in item:
            raise ValueError('Official historical index/field identity mismatch')
        date = dt.datetime.strptime(str(item['tradeDate']), '%Y%m%d').date().isoformat()
        if date in seen or not start <= date <= end:
            raise ValueError('Official historical dates duplicated/outside requested interval')
        seen.add(date)
        if date in trading_dates:
            rows.append({'code': code, 'date': date, 'values': {'pe_ttm': finite(item['peg'])}})
    rows.sort(key=lambda row: row['date'])
    # Leading unavailable valuations are not a decade of observations. Internal
    # source nulls remain null; the surrounding series is never interpolated.
    valid = [row['date'] for row in rows if row['values']['pe_ttm'] is not None]
    if not valid:
        return {}, []
    rows = [row for row in rows if valid[0] <= row['date'] <= valid[-1]]
    meta = {'label': expected, 'symbol': symbol, 'kind': 'core' if symbol.startswith('sh') else 'theme',
        'frequency': 'daily', 'metrics': {'pe_ttm': METRICS['pe_ttm']}, 'provider': '中证官网滚动PE历史',
        'sourceUrl': CSI_HISTORY + '?indexCode=' + code,
        'definition': '中证官网历史估值图的滚动市盈率（PETTM，原字段peg，并非PEG）。独立保存，不与PE1/PE2或其他供应商估值拼接；仅保留核实的交易日，缺失不填补。',
        'focus': {'931152': '创新药', '931151': '光伏', '399808': '新能源', '930707': '猪肉相关',
                  '000991': '医药', '000952': '房地产', '399967': '军工', '000932': '消费'}.get(code, '')}
    return {code: meta}, rows


def parse_funddb_chinext(payload, trading_dates):
    # This public series does not disclose an aggregation formula. Keep the
    # provider's PE identity; never call it CSI PETTM or Legu aggregate PE.
    if payload.get('code') != '399006.SZ' or payload.get('metric') != 'pe' or payload.get('name') != '创业板指':
        raise ValueError('Public ChiNext PE identity mismatch')
    values = payload.get('series')
    if not isinstance(values, list) or not values:
        raise ValueError('Public ChiNext daily history unavailable')
    rows, seen = [], set()
    for item in values:
        date = str(item['date']); dt.date.fromisoformat(date)
        if date in seen or 'value' not in item:
            raise ValueError('Public ChiNext daily dates/fields changed')
        seen.add(date)
        if date in trading_dates:
            rows.append({'code': '399006', 'date': date, 'values': {'provider_pe': finite(item['value'])}})
    rows.sort(key=lambda row: row['date'])
    valid = [row['date'] for row in rows if row['values']['provider_pe'] is not None]
    if not valid:
        raise ValueError('Public ChiNext history has no native PE observations')
    rows = [row for row in rows if valid[0] <= row['date'] <= valid[-1]]
    meta = {'label': '创业板指', 'symbol': 'sz399006', 'kind': 'core', 'frequency': 'daily',
        'provider': '韭圈儿公开PE历史', 'sourceUrl': FUNDDB_HISTORY + '?code=399006.SZ&metric=pe',
        'metrics': {'provider_pe': {'label': '公开PE（韭圈儿）', 'unit': '倍'}}, 'focus': '',
        'definition': '韭圈儿公开市盈率原序列；页面未披露加权方法，故不标为中证滚动PE、市场平均PE或乐咕整体PE，不跨源拼接。仅归档真实交易日，缺失不填补。'}
    return {'399006': meta}, rows


def parse_funddb_history(payload, code, metric, trading_dates):
    if metric not in ('pb', 'xilv') or code not in FUNDDB_CODES:
        raise ValueError('Unsupported public index metric')
    label, symbol = FUNDDB_CODES[code]
    suffix = 'SH' if code.startswith('000') else 'SZ' if code.startswith('399') else 'CSI'
    if (payload.get('code'), payload.get('name'), payload.get('metric')) != (code + '.' + suffix, label, metric):
        raise ValueError('Public index PB/dividend identity mismatch')
    values = payload.get('series')
    if not isinstance(values, list) or not values:
        raise ValueError('Public index PB/dividend history unavailable')
    field, title, unit = ('pb', 'PB', '倍') if metric == 'pb' else ('dividend_yield', '股息率', '%')
    rows, seen = [], set()
    for item in values:
        date = str(item['date']); dt.date.fromisoformat(date)
        if date in seen or 'value' not in item:
            raise ValueError('Public index PB/dividend dates/fields changed')
        seen.add(date)
        if date in trading_dates:
            rows.append({'code': code, 'date': date, 'values': {field: finite(item['value'])}})
    rows.sort(key=lambda row: row['date'])
    valid = [row['date'] for row in rows if row['values'][field] is not None]
    if not valid:
        raise ValueError('Public index PB/dividend has no native observations')
    rows = [row for row in rows if valid[0] <= row['date'] <= valid[-1]]
    observed = {row['date']: row for row in rows}
    # Explicit null gap markers are not observations or estimated values. They
    # stop the browser drawing a continuous line across missing source sessions.
    rows = [observed.get(date, {'code': code, 'date': date, 'values': {field: None}})
        for date in sorted(trading_dates) if valid[0] <= date <= valid[-1]]
    meta = {'label': label, 'symbol': symbol, 'kind': 'core' if symbol.startswith(('sh', 'sz')) else 'theme',
        'frequency': 'daily', 'provider': '韭圈儿公开' + title + '历史',
        'sourceUrl': FUNDDB_HISTORY + '?code=' + code + '.' + suffix + '&metric=' + metric,
        'metrics': {field: {'label': title + '（韭圈儿）', 'unit': unit}},
        'definition': '韭圈儿公开' + title + '原序列；加权细节未披露，独立保存，不与东方财富行业或中证其他估值口径拼接。仅归档真实交易日，日历缺口仅以null标记，不补数值。'
            + ('股息率按来源百分数原值保留，不冒充中证股息率1/2或另标TTM；温度需要反向。' if metric == 'xilv' else 'PB不标成滚动十二个月指标。'),
        'focus': {'931152': '创新药', '931151': '光伏', '399808': '新能源', '930707': '猪肉相关',
                  '000991': '医药', '000952': '房地产', '399967': '军工', '000932': '消费'}.get(code, '')}
    return {code: meta}, rows


class ValuationClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers['User-Agent'] = 'Mozilla/5.0'
        self.refused = set()

    def get(self, url, **kwargs):
        if url in self.refused:
            raise RuntimeError('Source declined this run; retain prior data and retry next scheduled run')
        last = None
        for attempt in range(3):
            try:
                result = self.session.get(url, timeout=40, **kwargs)
                result.raise_for_status()
                return result
            except requests.RequestException as exc:
                last = exc
                if getattr(exc.response, 'status_code', 0) in (401, 403):
                    self.refused.add(url)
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

    def trading_dates(self, start, end):
        """Use real SSE composite day bars as a session calendar, never as PE."""
        dates = set()
        url = 'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get'
        for year in range(int(start[:4]), int(end[:4]) + 1, 2):
            a, b = max(start, f'{year}-01-01'), min(end, f'{year + 1}-12-31')
            payload = self.get(url, params={'param': f'sh000001,day,{a},{b},640,'}).json()
            rows = (payload.get('data') or {}).get('sh000001', {}).get('day')
            if payload.get('code') != 0 or not isinstance(rows, list) or not rows:
                raise ValueError('Independent trading-session calendar unavailable')
            raw_dates = [str(row[0]) for row in rows]
            if len(raw_dates) >= 640 and min(raw_dates) >= a:
                raise ValueError('Trading-session calendar page truncated')
            for date in raw_dates:
                parsed = dt.date.fromisoformat(date)
                if a <= date <= b:
                    if parsed.weekday() > 4 or date in dates:
                        raise ValueError('Trading-session calendar invalid/duplicated')
                    dates.add(date)
        if not dates or max(dates) < (dt.date.fromisoformat(end) - dt.timedelta(days=15)).isoformat():
            raise ValueError('Trading-session calendar stale')
        return dates

    def csi_history(self, code, start, end, trading_dates):
        sessions = sorted(date for date in trading_dates if start <= date <= end)
        if not sessions:
            raise ValueError('No verified exchange sessions in requested interval')
        # A normal website chart request contains the full decade (<3,000 days).
        # One bounded request per index avoids dozens of tiny year queries that
        # trigger the provider's rate limit. Routine runs request only 14 days.
        a, b = sessions[0], sessions[-1]
        payload = self.get(CSI_HISTORY, params={'indexCode': code,
            'startDate': a.replace('-', ''), 'endDate': b.replace('-', '')}).json()
        objects, rows = parse_csi_history(payload, code, a, b, trading_dates)
        if not rows:
            raise ValueError('Official historical PE unavailable; prior history retained')
        if len(payload['data']) >= 3000 or (len(sessions) > 2000 and len(rows) < 1000):
            raise ValueError('Official decade history unexpectedly short/truncated')
        return objects, rows

    def funddb_chinext(self, trading_dates):
        payload = self.get(FUNDDB_HISTORY, params={'code': '399006.SZ', 'name': '创业板指',
            'metric': 'pe', 'years2': 10}).json()
        return parse_funddb_chinext(payload, trading_dates)

    def funddb_history(self, code, metric, trading_dates):
        label, _ = FUNDDB_CODES[code]
        suffix = 'SH' if code.startswith('000') else 'SZ' if code.startswith('399') else 'CSI'
        payload = self.get(FUNDDB_HISTORY, params={'code': code + '.' + suffix, 'name': label,
            'metric': metric, 'years2': 10}).json()
        objects, rows = parse_funddb_history(payload, code, metric, trading_dates)
        field = 'pb' if metric == 'pb' else 'dividend_yield'
        if len(trading_dates) > 2000 and sum(row['values'][field] is not None for row in rows) < 1000:
            raise ValueError('Public index decade history unexpectedly short; prior data retained')
        return objects, rows

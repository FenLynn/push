"""Recover published market observations, never expand month averages to days.

Public vendor data are secondary. Original dates/units remain explicit. This
module deliberately has no AkShare/legacy collector/database imports.
"""
import datetime as dt
import hashlib
import json
import time
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from core.long_market_history import LongMarketHistoryClient, EM, day
from core.macro_core_sources import row
from core.market_observation_sources import number, release

INDEX_VALUATIONS = {
    'sh000016': ('000016.SH', '上证50'),
    'sz399006': ('399006.SZ', '创业板指'),
    'sh000688': ('000688.SH', '科创50'),
    'sh000905': ('000905.SH', '中证500'),
    'sh000852': ('000852.SH', '中证1000'),
}
# Index PE snapshots now use the compact valuation archive. Keep the parser for
# compatibility/tests, but do not duplicate those five histories on every run.
SOURCES = ['commodityindex', 'energyindex', 'commodity', 'sox', 'pigtapes', 'margin', 'marketpe', 'marketreview']
PUBLIC = 'https://thisisatemplinkurlfortestverify.660415.xyz/api/finance/macro/series'
FUNDING_SNAPSHOT_KEY = 'dashboard:funding:v1'
SCHEMA = 'market-native-recovery-v1'


def jsonp_rows(text):
    start, end = text.find('['), text.rfind(']')
    if start < 0 or end < start:
        raise ValueError('Published JSONP array missing; never execute source scripts')
    data = json.loads(text[start:end + 1])
    if not isinstance(data, list) or not data:
        raise ValueError('Empty market history')
    return data


def parse_daily(rows, date_field, value_field, metric, label, unit, divisor=1):
    result = {}
    for item in rows:
        date = day(item[date_field]); value = number(item.get(value_field))
        if value is None:
            continue
        if date in result and result[date]['value'] != value / divisor:
            raise ValueError('Conflicting original daily observations')
        result[date] = row(metric, label, value / divisor, date, unit, 'daily', 'secondary')
    if not result:
        raise ValueError('No valid native daily observations')
    return list(result.values())


def parse_yahoo(payload, symbol, metric, label, now=None):
    data = payload['chart']['result'][0]
    if data['meta']['symbol'] != symbol:
        raise ValueError('Unexpected index symbol')
    dates, close = data['timestamp'], data['indicators']['quote'][0]['close']
    if len(dates) != len(close):
        raise ValueError('Index date/value alignment changed')
    zone = ZoneInfo(data['meta']['exchangeTimezoneName'])
    regular = data['meta'].get('currentTradingPeriod', {}).get('regular', {})
    now = time.time() if now is None else now
    rows = []
    for stamp, value in zip(dates, close):
        # Today's live quote is not a completed daily closing observation.
        if regular.get('end', 0) > now and stamp >= regular.get('start', float('inf')):
            continue
        date = dt.datetime.fromtimestamp(stamp, zone).date().isoformat()
        rows.append({'date': date, 'close': value})
    return parse_daily(rows, 'date', 'close', metric, label, '点')


def parse_margin(sh, sz):
    for payload in (sh, sz):
        keys = payload.get('keys', [])
        if [(k.get('name'), k.get('unit')) for k in keys[:2]] != [('融资买入额', '元'), ('融资余额', '元')]:
            raise ValueError('Margin column order/unit changed')
    records = []
    for date in sorted(set(sh['values']) & set(sz['values'])):
        a, b = sh['values'][date], sz['values'][date]
        if len(a) < 2 or len(b) < 2:
            raise ValueError('Margin row contract changed')
        buy = [number(a[0]), number(b[0])]; balance = [number(a[1]), number(b[1])]
        if any(v is None for v in buy + balance) or any(v <= 0 for v in balance):
            continue  # Missing market/zero placeholder is not a combined value.
        for metric, label, value in [('margin_balance', '沪深融资余额', sum(balance)), ('margin_buy', '沪深融资买入额', sum(buy))]:
            records.append(row(metric, label, value / 1e8, day(date), '亿元', 'daily', 'secondary'))
    return records


def parse_monthly_valuation(values, fields):
    months, dates, records = {}, set(), []
    for item in values:
        date = day(item['date'])
        if date in dates:
            raise ValueError('Duplicate valuation observation date')
        dates.add(date)
        months[date[:7]] = months.get(date[:7], 0) + 1
        if months[date[:7]] > 3:
            raise ValueError('Valuation cadence changed; explicit frequency review required')
        for field, metric, label in fields:
            if (value := number(item.get(field))) is not None:
                records.append({**row(metric, label, value, date, '倍', 'monthly', 'secondary'),
                                'observationStatus': 'source-monthly-snapshot'})
    return records


def same_day_equity_yield_spread(values, rates):
    records = []
    for item in values:
        date = day(item['date']); pe = number(item.get('middleTtmPe')); rate = number(rates.get(date))
        if pe is not None and pe > 0 and rate is not None:
            records.append(row('equity_yield_spread', '沪深300市盈率倒数减同日国债收益率',
                100 / pe - rate, date, '百分点', 'monthly', 'derived'))
    return records


class MarketNativeClient(LongMarketHistoryClient):
    hosts = LongMarketHistoryClient.hosts | {'stock2.finance.sina.com.cn', 'cdn.jin10.com',
        'query1.finance.yahoo.com', 'legulegu.com', 'proxy.finance.qq.com', 'thisisatemplinkurlfortestverify.660415.xyz'}

    def __init__(self, archive=None, *, incremental=False):
        super().__init__()
        self.archive = archive
        self.incremental = incremental
        self.funding_snapshot = None

    def stored_series(self, sid, metric, unit):
        """Read already-authorized KV directly, never through the protected UI.

        This is a read of the original snapshot/shards, not a new source, a
        proxy, or an expansion of monthly data into daily observations.
        """
        if self.archive is None:
            raise ValueError('An existing KV archive is required for native series reuse')
        if sid.startswith('finance.fundflow.all.'):
            if self.funding_snapshot is None:
                self.funding_snapshot = self.archive.read(FUNDING_SNAPSHOT_KEY)
            payload = (self.funding_snapshot or {}).get('payload') or {}
            matches = [s for s in payload.get('series', []) if s.get('id') == sid]
            if payload.get('version') != 1 or len(matches) != 1:
                raise ValueError('Existing funding KV snapshot missing/ambiguous')
            meta = matches[0]
            points = []
            for point in meta.get('points', []):
                if not isinstance(point, list) or len(point) != 2:
                    raise ValueError('Existing funding KV point contract changed')
                points.append({'date': point[0], 'value': point[1], 'quality': meta.get('quality', 'derived')})
        else:
            matches = [s for s in self.archive.original['series'] if s.get('id') == sid]
            if len(matches) != 1:
                raise ValueError('Existing macro KV series missing/ambiguous')
            meta = matches[0]
            points = []
            for ref in self.archive.original['parts'].values():
                if ref['group'] != meta['group']:
                    continue
                shard = self.archive.shard(ref['group'], ref['year'])
                stored = shard['series'].get(sid)
                if stored:
                    if any(stored.get(k) != meta.get(k) for k in ('frequency', 'unit', 'metric')):
                        raise ValueError('Existing KV shard metadata mismatch')
                    points.extend(stored.get('points', {}).values())
            if len(points) != meta.get('count'):
                raise ValueError('Existing KV daily history incomplete')
        if meta.get('frequency') != 'daily' or meta.get('unit') != unit or meta.get('metric') != metric:
            raise ValueError('Existing KV series unit/frequency/identity changed')
        checked = {}
        for point in points:
            date, value = day(point['date']), number(point.get('value'))
            if value is None or date in checked:
                raise ValueError('Invalid/duplicate existing KV daily observation')
            checked[date] = {**point, 'date': date, 'value': value}
        if not checked:
            raise ValueError('Existing KV daily series is empty')
        return {'storage': 'kv', 'resolution': 'daily', 'series': {k: v for k, v in meta.items() if k != 'points'},
                'points': [checked[date] for date in sorted(checked)]}

    def source_release(self, group, url, payload, records, source):
        if hasattr(getattr(self.archive, 'kv', None), 'book'):
            # Live evidence is the record digest + source contract, never a raw replay.
            payload = {'source': url, 'schema': SCHEMA}
        return release(group, url, json.dumps(payload, ensure_ascii=False, separators=(',', ':')),
                       records, source, schema=SCHEMA)

    def index_close(self, symbol, metric, label):
        if symbol in ('000001.SS', '000300.SS'):
            code = 'sh' + symbol.split('.')[0]
            url = 'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get'
            if not hasattr(self, 'china_indices'):
                self.china_indices = {}
            if code not in self.china_indices:
                pages, rows = [], []
                now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
                until = now.date() if now.time() >= dt.time(15, 5) else now.date() - dt.timedelta(days=1)
                first = dt.date(1990 if code == 'sh000001' else 2005, 1, 1)
                history = getattr(self.archive, 'original', {}).get('series', [])
                latest = next((item['latest']['date'] for item in history
                               if item.get('metric') == metric and item.get('latest')
                               and item.get('group') == ('margin' if code == 'sh000001' else 'marketreview')), None)
                if self.incremental and latest:
                    first = dt.date.fromisoformat(latest) - dt.timedelta(days=90)
                for year in range(first.year, until.year + 1, 2):
                    start = max(first, dt.date(year, 1, 1)).isoformat()
                    end = min(dt.date(year + 1, 12, 31), until).isoformat()
                    payload = json.loads(self.get(url + '?' + urlencode({'param':
                        f'{code},day,{start},{end},640,'})))
                    data = payload.get('data')
                    if payload.get('code') != 0 or not isinstance(data, dict) or not isinstance(data.get(code), dict):
                        raise ValueError('Index day-bar page unavailable')
                    data = data[code].get('day')
                    if (not isinstance(data, list) or (len(data) >= 640 and min(item[0] for item in data) >= start)):
                        raise ValueError('Index raw day-bar contract changed/truncated')
                    pages.append(payload)
                    # The provider may return the last 640 bars even for a
                    # shorter current interval. Accept only if it reaches back
                    # before our start, proving the requested interval fits.
                    rows += [{'date': item[0], 'close': item[2]} for item in data if start <= item[0] <= end]
                if not rows or (not (self.incremental and latest) and len(rows) < 365):
                    raise ValueError('Index native history unexpectedly short; previous history retained')
                self.china_indices[code] = ({'symbol': code, 'rawDayPages': pages}, rows)
            payload, rows = self.china_indices[code]
            parsed = parse_daily(rows, 'date', 'close', metric, label, '点')
            if not parsed or (not self.incremental and len(parsed) < 365):
                raise ValueError('Index pages did not provide distinct complete daily history')
            return payload, parsed, url + '?symbol=' + code + '&period=day'
        url = 'https://query1.finance.yahoo.com/v8/finance/chart/' + symbol
        payload = json.loads(self.get(url + '?' + urlencode({'period1': 0, 'period2': int(time.time()), 'interval': '1d'})))
        return payload, parse_yahoo(payload, symbol, metric, label), url

    def legu(self, page, endpoint, params):
        html = self.get('https://legulegu.com/stockdata/' + page)
        csrf = BeautifulSoup(html, 'html.parser').select_one('meta[name="_csrf"]')
        if not csrf:
            raise ValueError('Public valuation form missing; no challenge bypass')
        # Public page's normal CSRF + date-token contract, no account/API secret.
        token = hashlib.md5(dt.date.today().isoformat().encode()).hexdigest()
        url = 'https://legulegu.com/api/' + endpoint
        response = self.session.get(url, params={**params, 'token': token},
            headers={'X-CSRF-Token': csrf['content']}, timeout=30)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload.get('data'), list) or not payload['data']:
            raise ValueError('Valuation data unavailable')
        return payload, url

    def collect(self, source):
        if source.startswith('valuation_'):
            symbol = source.removeprefix('valuation_')
            code, label = INDEX_VALUATIONS[symbol]
            # Keep exact index identities and source observation dates. The
            # public endpoint exposes monthly snapshots, not a daily history.
            time.sleep(1)
            data, url = self.legu('sz50-ttm-lyr', 'stockdata/index-basic-pe', {'indexCode': code})
            yield self.source_release('marketreview', url + '?indexCode=' + code, data,
                parse_monthly_valuation(data['data'], [
                    ('addTtmPe', symbol + '_weighted_pe', label + '滚动整体PE（原始月度）'),
                    ('middleTtmPe', symbol + '_median_pe', label + '滚动PE中位数（原始月度）'),
                ]), '乐咕公开指数原始月度PE；保留原始日期，不扩展日频')
        elif source in ('commodityindex', 'energyindex'):
            code = 'EMI00662535' if source == 'commodityindex' else 'EMI00662539'
            params = {'reportName': 'RPT_INDUSTRY_INDEX', 'columns': 'REPORT_DATE,INDICATOR_VALUE',
                      'filter': f'(INDICATOR_ID="{code}")', 'pageSize': 500, 'sortColumns': 'REPORT_DATE', 'sortTypes': 1}
            data = self.pages_data(EM, params)
            yield self.source_release(source, EM + '?' + urlencode({'reportName': params['reportName'], 'filter': params['filter']}), data,
                parse_daily(data, 'REPORT_DATE', 'INDICATOR_VALUE', 'index', '大宗商品价格指数' if source == 'commodityindex' else '能源价格指数', '点'),
                '东方财富原始日度行业指数')
        elif source in ('commodity', 'pigtapes'):
            foreign = source == 'commodity'
            url = 'https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_history=/' + (
                'GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=GC&source=web' if foreign else 'InnerFuturesNewService.getDailyKLine?symbol=LH0')
            text = self.get(url); data = jsonp_rows(text)
            rows = parse_daily(data, 'date' if foreign else 'd', 'close' if foreign else 'c',
                               'close' if foreign else 'futures_price', 'COMEX黄金收盘' if foreign else '大商所生猪主连收盘',
                               '美元/盎司' if foreign else '元/公斤', 1 if foreign else 1000)
            if foreign:
                rows = [r for r in rows if r['date'] < dt.date.today().isoformat()]
                # Retain older monthly averages as a distinct KV metric. They
                # must never be spliced into this vendor's rolling daily window.
                if not getattr(self, 'existing_commodity_rollup', False):
                    try:
                        old = json.loads(self.get(PUBLIC + '?id=finance.kvcore.commodity.close_monthly_archive'))
                    except RuntimeError:
                        old = json.loads(self.get(PUBLIC + '?id=finance.commodity.all.close&from=0001-01-01&resolution=monthly'))
                    if old.get('resolution') != 'monthly' or not old.get('points'):
                        raise ValueError('Earlier gold monthly archive must be retained separately before native replacement')
                    archived = [row('close_monthly_archive', 'COMEX黄金（旧月均归档）', p['value'], day(p['date']),
                                    '美元/盎司', 'monthly', 'archived_aggregate') for p in old['points']]
                    yield self.source_release('commodity', PUBLIC + '?id=finance.commodity.all.close#retained-monthly-archive',
                        {'points': old['points'], 'originalSeries': old.get('series'), 'resolution': 'monthly'}, archived,
                        '既有公开月均归档；不扩展日频，与原始日线分开保存')
            yield self.source_release('commodity' if foreign else 'pig', url, data, rows,
                '新浪供应商主连续原始日线（本系统不另行复权或拼接）')
        elif source == 'sox':
            data, records, url = self.index_close('^SOX', 'close', '费城半导体指数收盘')
            yield self.source_release('sox', url, data, records, 'Yahoo公开SOX指数原始收盘（剔除未收盘当日）')
        elif source == 'margin':
            urls = ['https://cdn.jin10.com/data_center/reports/fs_1.json', 'https://cdn.jin10.com/data_center/reports/fs_2.json']
            sh, sz = [json.loads(self.get(url)) for url in urls]
            records = {(r['metric'], r['date']): r for r in parse_margin(sh, sz)}
            origins = {'sh': sh, 'sz': sz}
            for metric in ('margin_balance', 'margin_buy'):
                url = PUBLIC + '?' + urlencode({'id': 'finance.fundflow.all.' + metric, 'from': '0001-01-01'})
                payload = self.stored_series('finance.fundflow.all.' + metric, metric, '亿元'); meta = payload['series']
                if payload.get('storage') != 'kv' or meta.get('frequency') != 'daily' or meta.get('unit') != '亿元' or meta.get('metric') != metric:
                    raise ValueError('Existing exchange tail must be native daily KV in the same unit')
                origins[metric] = payload
                for point in payload['points']:
                    if (value := number(point.get('value'))) is not None:
                        records[(metric, day(point['date']))] = {**row(metric, meta['label'], value, day(point['date']), '亿元', 'daily', point.get('quality', 'derived')),
                            'sourceUrl': url, 'sourceName': '沪深交易所既有KV同日真实合计'}
            yield self.source_release('margin', urls[0] + '#both-exchanges-with-kv-tail', origins, list(records.values()),
                '金十公开沪深同日融资原值合计；近期使用交易所既有KV真实合计')
            data, records, url = self.index_close('000001.SS', 'sh_close', '上证指数收盘')
            yield self.source_release('margin', url, data, records, '腾讯公开上证指数原始day日线（非复权字段）')
        elif source == 'marketpe':
            data, url = self.legu('shanghaiPE', 'stock-data/market-pe', {'marketId': '1'})
            yield self.source_release('marketpe', url, data,
                parse_monthly_valuation(data['data'], [('pe', 'pe', '上证平均市盈率（原始月度）')]), '乐咕公开原始月度PE（不扩展日频）')
            data, records, url = self.index_close('000001.SS', 'sh_close', '上证指数收盘')
            yield self.source_release('marketpe', url, data, records, '腾讯公开上证指数原始day日线（非复权字段）')
        elif source == 'marketreview':
            data, url = self.legu('sz50-ttm-lyr', 'stockdata/index-basic-pe', {'indexCode': '000300.SH'})
            valuation = data
            yield self.source_release('marketreview', url + '?indexCode=000300.SH', data,
                parse_monthly_valuation(data['data'], [('addTtmPe', 'weighted_pe', '沪深300滚动PE（原始月度）'),
                    ('middleTtmPe', 'median_pe', '沪深300滚动PE中位数（原始月度）')]), '乐咕公开沪深300原始月度估值')
            data, records, url = self.index_close('000300.SS', 'csi300_close', '沪深300指数收盘')
            yield self.source_release('marketreview', url, data, records, '腾讯公开沪深300原始day日线（非复权字段）')
            url = PUBLIC + '?id=finance.kvcore.bond.y10'
            bonds = self.stored_series('finance.kvcore.bond.y10', 'y10', '%')
            if bonds.get('storage') != 'kv' or bonds.get('resolution') != 'daily':
                raise ValueError('Native bond history must be an existing daily KV sequence')
            rates = {p['date']: p['value'] for p in bonds['points']}
            yield self.source_release('marketreview', url, bonds,
                [{**row('bond_10y', '中国十年国债收益率', p['value'], p['date'], '%', 'daily', p.get('quality', 'secondary')),
                  'sourceUrl': p.get('sourceUrl') or url} for p in bonds['points']], '既有KV原始日度中国10年国债收益率（非月均）')
            spreads = same_day_equity_yield_spread(valuation['data'], rates)
            yield self.source_release('marketreview', url + '#same-day-monthly-equity-yield-spread',
                {'valuation': valuation, 'bond': bonds}, spreads, '100/中位数PE - 同日10年国债收益率；不前向填充或使用未来值')
        else:
            raise ValueError('Unsupported native recovery source')

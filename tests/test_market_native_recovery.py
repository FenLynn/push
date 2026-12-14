import copy
import datetime as dt
import subprocess
import sys
import unittest

import json
from urllib.parse import urlparse, parse_qs
from core.market_native_recovery import (jsonp_rows, parse_daily, parse_margin, parse_monthly_valuation,
                                        parse_yahoo, MarketNativeClient, SCHEMA, same_day_equity_yield_spread,
                                        INDEX_VALUATIONS)
from unittest.mock import patch
from core.macro_core_kv import MacroKVArchive, MemoryKV
from scripts.collect_market_native import ingest_native


class NativeRecoveryTests(unittest.TestCase):
    def test_incremental_cn_closes_skip_open_session_and_only_query_recent_window(self):
        from types import SimpleNamespace
        class Noon(dt.datetime):
            @classmethod
            def now(cls,tz=None):
                return cls(2026,12,14,12,30,tzinfo=tz)
        archive=SimpleNamespace(original={'series':[{'group':'margin','metric':'sh_close',
                                                   'latest':{'date':'2026-12-11'}}]})
        client=MarketNativeClient(archive=archive,incremental=True)
        days=[['2026-12-11',100,101],['2026-12-14',99,99]]
        response=json.dumps({'code':0,'data':{'sh000001':{'day':days}}})
        with patch('core.market_native_recovery.dt.datetime', Noon), patch.object(client,'get',return_value=response) as get:
            _,rows,_=client.index_close('000001.SS','sh_close','test')
        get.assert_called_once()
        self.assertEqual([r['date'] for r in rows],['2026-12-11'])
        params=parse_qs(urlparse(get.call_args.args[0]).query)['param'][0].split(',')
        self.assertEqual(params[2:4],['2026-09-12','2026-12-13'])

    def test_reuses_native_funding_and_bond_kv_without_protected_http(self):
        kv = MemoryKV()
        funding = {'id': 'finance.fundflow.all.margin_balance', 'metric': 'margin_balance',
                   'label': 'TEST balance', 'frequency': 'daily', 'unit': '亿元',
                   'points': [['2026-12-03', 123.45], ['2026-12-04', 124.5]]}
        kv.put('dashboard:funding:v1', json.dumps({'payload': {'version': 1, 'series': [funding]}}))
        archive = MacroKVArchive(kv)
        archive.ingest({'group': 'bond', 'url': 'https://datacenter.eastmoney.com/api/data/get',
                        'source': 'TEST ONLY', 'schema': 'test', 'text': 'TEST ONLY',
                        'publishedAt': None, 'publishedDate': None,
                        'records': [{'metric': 'y10', 'label': 'TEST bond', 'unit': '%', 'frequency': 'daily',
                                     'date': '2002-01-04', 'value': 3.1}]})
        archive.publish()
        client = MarketNativeClient(MacroKVArchive(kv))
        with patch.object(client, 'get', side_effect=AssertionError('Protected HTTP must not be called')):
            tail = client.stored_series(funding['id'], 'margin_balance', '亿元')
            bond = client.stored_series('finance.kvcore.bond.y10', 'y10', '%')
        self.assertEqual([p['value'] for p in tail['points']], [123.45, 124.5])
        self.assertEqual([(p['date'], p['value']) for p in bond['points']], [('2002-01-04', 3.1)])
        self.assertEqual(bond['points'][0]['sourceUrl'], 'https://datacenter.eastmoney.com/api/data/get')

    def test_kv_reuse_rejects_monthly_units_duplicates_and_missing_history(self):
        for changes in ({'frequency': 'monthly'}, {'unit': '元'}, {'metric': 'wrong'},
                        {'points': [['2026-12-04', 1], ['2026-12-04', 2]]}, {'points': []}):
            kv = MemoryKV()
            meta = {'id': 'finance.fundflow.all.margin_buy', 'metric': 'margin_buy', 'unit': '亿元',
                    'frequency': 'daily', 'points': [['2026-12-04', 1]], **changes}
            kv.put('dashboard:funding:v1', json.dumps({'payload': {'version': 1, 'series': [meta]}}))
            with self.assertRaises(ValueError):
                MarketNativeClient(MacroKVArchive(kv)).stored_series(meta['id'], 'margin_buy', '亿元')
        with self.assertRaisesRegex(ValueError, 'required'):
            MarketNativeClient().stored_series('finance.kvcore.bond.y10', 'y10', '%')

    def test_margin_collector_reads_kv_tail_not_dashboard_endpoint(self):
        kv = MemoryKV()
        series = [{'id': 'finance.fundflow.all.' + metric, 'metric': metric, 'label': metric,
                   'frequency': 'daily', 'unit': '亿元', 'points': [['2026-12-04', value]]}
                  for metric, value in [('margin_balance', 8), ('margin_buy', 4)]]
        kv.put('dashboard:funding:v1', json.dumps({'payload': {'version': 1, 'series': series}}))
        client = MarketNativeClient(MacroKVArchive(kv))
        data = {'keys': [{'name': '融资买入额', 'unit': '元'}, {'name': '融资余额', 'unit': '元'}],
                'values': {'2010-03-31': [1e8, 2e8]}}
        def get(url):
            self.assertTrue(url.startswith('https://cdn.jin10.com/'), url)
            return json.dumps(data)
        index = parse_daily([{'date': '2026-12-04', 'close': 3000}], 'date', 'close', 'sh_close', 'TEST', '点')
        with patch.object(client, 'get', side_effect=get), patch.object(client, 'index_close', return_value=({}, index, 'https://proxy.finance.qq.com/test')):
            releases = list(client.collect('margin'))
        records = releases[0]['records']
        self.assertEqual({r['date'] for r in records}, {'2010-03-31', '2026-12-04'})
        self.assertEqual(next(r['value'] for r in records if r['date'] == '2026-12-04' and r['metric'] == 'margin_balance'), 8)

    def test_index_valuation_retains_index_identity_and_monthly_dates(self):
        client = MarketNativeClient()
        for symbol, (code, label) in INDEX_VALUATIONS.items():
            with patch.object(client, 'legu', return_value=({'data': [
                {'date': '2020-07-31', 'addTtmPe': 20, 'middleTtmPe': 25},
                {'date': '2020-08-31', 'addTtmPe': 21, 'middleTtmPe': 26},
            ]}, 'https://legulegu.com/api/stockdata/index-basic-pe')) as source, patch('time.sleep'):
                releases = list(client.collect('valuation_' + symbol))
            source.assert_called_once_with('sz50-ttm-lyr', 'stockdata/index-basic-pe', {'indexCode': code})
            self.assertEqual(len(releases), 1)
            release = releases[0]
            self.assertEqual(release['group'], 'marketreview')
            self.assertIn(code, release['url'])
            self.assertEqual({r['metric'] for r in release['records']}, {symbol + '_weighted_pe', symbol + '_median_pe'})
            self.assertEqual({r['date'] for r in release['records']}, {'2020-07-31', '2020-08-31'})
            self.assertTrue(all(r['frequency'] == 'monthly' and label in r['label'] for r in release['records']))

    def test_jsonp_is_only_parsed_never_executed_and_conflicts_are_rejected(self):
        data = jsonp_rows('/* script must not execute */ var x=([{"d":"2021-01-08","c":"26805"}]);')
        records = parse_daily(data, 'd', 'c', 'futures_price', 'TEST ONLY', '元/公斤', 1000)
        self.assertEqual(records[0]['value'], 26.805)
        self.assertEqual(records[0]['frequency'], 'daily')
        with self.assertRaises(ValueError):
            parse_daily(data + [{'d': '2021-01-08', 'c': 1}], 'd', 'c', 'futures_price', 'TEST', '元/公斤', 1000)

    def test_margin_uses_both_markets_same_day_and_declared_yuan_units_only(self):
        keys = [{'name': '融资买入额', 'unit': '元'}, {'name': '融资余额', 'unit': '元'}]
        sh = {'keys': keys, 'values': {'2010-03-31': [1e8, 2e8], '2010-04-01': [1e8, 3e8]}}
        sz = {'keys': keys, 'values': {'2010-03-31': [3e8, 4e8], '2010-04-02': [1e8, 0]}}
        records = parse_margin(sh, sz)
        self.assertEqual({r['metric']: r['value'] for r in records}, {'margin_balance': 6, 'margin_buy': 4})
        self.assertEqual({r['date'] for r in records}, {'2010-03-31'})
        changed = copy.deepcopy(sz); changed['keys'][0]['unit'] = '亿元'
        with self.assertRaises(ValueError): parse_margin(sh, changed)

    def test_original_monthly_valuation_dates_are_not_expanded_or_averaged(self):
        records = parse_monthly_valuation([{'date': '2024-05-30', 'pe': 13.21}, {'date': '2024-05-31', 'pe': 13.18}], [('pe', 'pe', 'TEST')])
        self.assertEqual([(r['date'], r['value']) for r in records], [('2024-05-30', 13.21), ('2024-05-31', 13.18)])
        self.assertTrue(all(r['frequency'] == 'monthly' for r in records))
        with self.assertRaises(ValueError):
            parse_monthly_valuation([{'date': f'2024-05-{d:02}', 'pe': 13} for d in range(1, 20)], [('pe', 'pe', 'TEST')])

    def test_unclosed_us_session_is_not_a_daily_closing_observation(self):
        payload = {'chart': {'result': [{'meta': {'symbol': '^SOX', 'exchangeTimezoneName': 'America/New_York',
            'currentTradingPeriod': {'regular': {'start': 1704205800, 'end': 1704229200}}},
            'timestamp': [1704119400, 1704205800], 'indicators': {'quote': [{'close': [100, 101]}]}}]}}
        rows = parse_yahoo(payload, '^SOX', 'close', 'TEST', now=1704210000)
        self.assertEqual([r['value'] for r in rows], [100])
        with self.assertRaises(ValueError): parse_yahoo(payload, 'WRONG', 'close', 'TEST')

    def test_equity_yield_spread_uses_only_same_day_observations_not_nearest_or_future_rates(self):
        values = [{'date': '2026-01-31', 'middleTtmPe': 20}, {'date': '2026-02-28', 'middleTtmPe': 25}]
        rows = same_day_equity_yield_spread(values, {'2026-01-30': 2, '2026-02-28': 1.8})
        self.assertEqual([(r['date'], r['value']) for r in rows], [('2026-02-28', 2.2)])
        self.assertEqual(rows[0]['quality'], 'derived')

    def test_index_windows_are_bounded_and_cached_but_never_truncated(self):
        client = MarketNativeClient(); calls = []
        def get(url):
            calls.append(url); params = parse_qs(urlparse(url).query)['param'][0].split(',')
            code, start, end = params[0], dt.date.fromisoformat(params[2]), dt.date.fromisoformat(params[3])
            rows = []
            while start <= end:
                if start.weekday() < 5: rows.append([start.isoformat(), 1, 2])
                start += dt.timedelta(days=1)
            return json.dumps({'code': 0, 'data': {code: {'day': rows}}})
        client.get = get
        _, rows, _ = client.index_close('000300.SS', 'close', 'TEST ONLY')
        self.assertEqual(rows[0]['date'], '2005-01-03')
        n = len(calls)
        client.index_close('000300.SS', 'comparison', 'TEST ONLY')
        self.assertEqual(len(calls), n)
        self.assertGreater(len(rows), 365)

    def test_incremental_window_retains_all_previously_imported_history(self):
        url = 'https://datacenter-web.eastmoney.com/test'
        data = {'group': 'commodityindex', 'url': url, 'source': 'TEST ONLY', 'schema': SCHEMA, 'text': 'TEST',
                'publishedAt': None, 'publishedDate': None,
                'records': parse_daily([{'date': '2011-12-05', 'value': 999}, {'date': '2026-12-03', 'value': 1000}], 'date', 'value', 'index', 'TEST', '点')}
        kv = MemoryKV(); first = MacroKVArchive(kv); ingest_native(first, data); first.publish()
        second = MacroKVArchive(kv); update = copy.deepcopy(data)
        update['records'].append({**update['records'][-1], 'date': '2026-12-04', 'value': 1001})
        ingest_native(second, update); second.publish()
        self.assertEqual(second.manifest['series'][0]['count'], 3)
        self.assertEqual(second.manifest['series'][0]['firstDate'], '2011-12-05')
        self.assertEqual(second.manifest['series'][0]['latest']['value'], 1001)

    def test_new_entrypoint_never_imports_sql_or_legacy_collectors(self):
        code = '''import importlib.abc,sys
class Block(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path,target=None):
  if any(x in fullname.lower() for x in ('d1_client','data_archive','sqlite','sources.finance','finance_funding')):raise RuntimeError('Database forbidden')
sys.meta_path.insert(0,Block())
import scripts.collect_market_native,core.market_native_recovery
'''
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

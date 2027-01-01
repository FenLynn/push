import csv
import io
import json
import subprocess
import sys
import unittest
from core.market_observation_sources import (parse_nbs, parse_sofr, parse_food, parse_repo,
    parse_repo_history, parse_real_yields, parse_worldbank, number, nbs_date)
from core.macro_core_kv import MacroKVArchive, MemoryKV
from scripts.recover_macro_staging import verify_staged, ingest_staged


def article(title, body):
    return f'<title>{title}</title><p>2026/12/02 09:30</p><div id="zoom">{body}</div>'


def table(rows):
    return '<table>' + ''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in r) + '</tr>' for r in rows) + '</table>'


class MarketObservationsTests(unittest.TestCase):
    def test_staging_recovery_checks_source_and_content_hash(self):
        kv = MemoryKV(); archive = MacroKVArchive(kv)
        doc = parse_nbs(article('2026年11月中旬流通领域重要生产资料市场价格变动情况',
            table([['电解铜（1#）', '吨', 100, 0, 0]])), 'https://www.stats.gov.cn/test', 'materialprices')
        archive.ingest(doc)
        key, staged = next(iter(archive.pending.items()))
        self.assertTrue(verify_staged(key, staged, 'materialprices'))
        self.assertFalse(verify_staged(key, staged, 'capacity'))
        recovered = MacroKVArchive(kv, '2030-01-01T00:00:00Z')
        ingest_staged(recovered, key, staged)
        self.assertNotIn(key, recovered.pending, 'Recovery must not overwrite an existing immutable release')
        point = next(iter(next(iter(recovered.shards.values()))['series'].values()))['points']['2026-11-20']
        self.assertEqual(point['firstSeenAt'], staged['firstSeenAt'])
        staged['records'][0]['value'] = 999
        with self.assertRaises(ValueError): verify_staged(key, staged, 'materialprices')
    def test_orphan_history_bundles_are_not_replayed_as_individual_articles(self):
        from scripts.backfill_macro_history import bundle_releases
        archive = MacroKVArchive(MemoryKV())
        release = parse_nbs(article('2026年11月中旬流通领域重要生产资料市场价格变动情况',
            table([['电解铜（1#）', '吨', 100, 0, 0]])), 'https://www.stats.gov.cn/test', 'materialprices')
        archive.ingest(bundle_releases('materialprices', [release], '2026'))
        key, doc = next(iter(archive.pending.items()))
        self.assertFalse(verify_staged(key, doc, 'materialprices'))
        doc['records'][0]['value'] = 999
        with self.assertRaises(ValueError): verify_staged(key, doc, 'materialprices')
    def test_fourth_quarter_is_december_not_the_publication_january(self):
        self.assertEqual(nbs_date('2025年四季度全国规模以上工业产能利用率'), '2025-12-31')
        self.assertEqual(nbs_date('2024年第四季度全国工业产能利用率'), '2024-12-31')
    def test_failed_bulk_staging_cannot_publish_manifest(self):
        kv = MemoryKV()
        kv.put_many = lambda items: {'success': False, 'error': 'HTTP 403'}
        r = parse_sofr({'refRates': [{'type': 'SOFR', 'effectiveDate': '2026-12-01', 'percentRate': 4}]}, 'https://markets.newyorkfed.org/test')
        archive = MacroKVArchive(kv); archive.ingest(r)
        with self.assertRaises(RuntimeError): archive.publish()
        self.assertNotIn('dashboard:macro-core:v1', kv.values)

    def test_missing_is_never_zero(self):
        for v in ['...', '…', 'NaN', None, '--', '', float('nan'), float('inf')]:
            self.assertIsNone(number(v))
        self.assertEqual(number('-0.25'), -.25)

    def test_materials_fixed_grade_unit_and_statistical_period(self):
        # Test-only fixture, not a real price report.
        html = article('2026年11月中旬流通领域重要生产资料市场价格变动情况',
            table([['电解铜（1#）', '吨', '100', '1', '1'], ['螺纹钢（Φ20mm，HRB400）', '吨', '1', '1', '1']]))
        r = parse_nbs(html, 'https://www.stats.gov.cn/test', 'materialprices')
        self.assertEqual(len(r['records']), 1, 'Never join HRB400 and HRB400E')
        self.assertEqual(r['records'][0]['date'], '2026-11-20')
        self.assertEqual(r['records'][0]['frequency'], 'dekadal')
        with self.assertRaises(ValueError):
            parse_nbs(html.replace('<td>吨</td>', '<td>千克</td>'), r['url'], 'materialprices')

    def test_pmi_does_not_take_service_table_as_manufacturing(self):
        a = table([['2026年11月', 50, 51, 52, 53, 54, 55]])
        b = table([['2026年11月', 41, 42, 43, 44, 45, 46, 47, 48]])
        c = table([['2026年11月', 1, 2, 3, 4, 5, 6]])
        r = parse_nbs(article('2026年11月中国采购经理指数运行情况', a + b + c), 'https://www.stats.gov.cn/test', 'pmistructure')
        self.assertEqual(len(r['records']), 14)
        self.assertEqual(next(x['value'] for x in r['records'] if x['metric'] == 'new_orders'), 52)
        self.assertEqual(next(x['value'] for x in r['records'] if x['metric'] == 'input_prices'), 44)

    def test_cpi_month_over_month_and_year_over_year_do_not_swap(self):
        html = article('2026年10月份居民消费价格', table([['其中：不包括食品和能源', .1, .8, 1.2], ['服务', .2, .7, .9]]))
        r = parse_nbs(html, 'https://www.stats.gov.cn/test', 'coreprices')
        v = {x['metric']: x['value'] for x in r['records']}
        self.assertEqual(v['core_mom'], .1); self.assertEqual(v['core_yoy'], .8)

    def test_income_cumulative_not_quarterly_difference(self):
        html = article('2026年前三季度居民收入和消费支出情况', table([
            ['（一）全国居民人均可支配收入', 100, '5.3（4.4）'], ['（三）全国居民人均消费支出', 50, '3.6（2.7）']]))
        r = parse_nbs(html, 'https://www.stats.gov.cn/test', 'householdincome')
        self.assertTrue(all(x['date'] == '2026-09-30' for x in r['records']))
        self.assertEqual(r['records'][0]['metric'], 'income_ytd')
        self.assertEqual(r['records'][2]['value'], 4.4)

    def test_food_current_rebased_only_and_array_alignment(self):
        data = [['2026年12月02日'], ['农产品批发价格200指数'], ['100']]
        r = parse_food(data, 'https://zdscxx.moa.gov.cn/nyb/200zs')
        self.assertIn('2026调整后', r['source'])
        with self.assertRaises(ValueError): parse_food([[], ['x'], []], r['url'])

    def test_repo_uses_weighted_not_last_price_and_marks_intraday(self):
        r = parse_repo({'data': {'showDateCN': '2026-12-03 12:00'}, 'records': [
            {'date': '26-12-03', 'productCode': 'DR007', 'latestRate': '9', 'weightedRate': '1.2'}]}, 'https://www.chinamoney.com.cn/test')
        p = r['records'][0]
        self.assertEqual(p['value'], 1.2); self.assertEqual(p['observationStatus'], 'intraday')
        kv = MemoryKV(); archive = MacroKVArchive(kv); archive.ingest(r); archive.publish()
        self.assertEqual(archive.manifest['series'][0]['latest']['observedAt'], '2026-12-03T12:00:00+08:00')
        h = parse_repo_history('2026-12-02,,,,,,1.1,1.2,1.3\n', 'https://www.chinamoney.com.cn/history')
        self.assertEqual(h['records'][1]['value'], 1.2)

    def test_repo_chart_never_confirms_unfinished_day(self):
        import datetime as dt
        from core.market_observation_sources import MarketObservationClient
        today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
        client = MarketObservationClient()
        client.get = lambda url: f'2023-10-20,,,,,,1.1,,1.3\n{today},,,,,,1.3,1.4,1.5\n'
        history = next(client.collect('reporates'))
        self.assertEqual([(r['date'], r['metric']) for r in history['records']], [('2023-10-20', 'dr001')])

    def test_sofr_not_unaudited_other_rate(self):
        r = parse_sofr({'refRates': [{'type': 'SOFR', 'effectiveDate': '2026-12-01', 'percentRate': 4, 'volumeInBillions': 10},
                                   {'type': 'OTHER', 'effectiveDate': '2026-12-01', 'percentRate': 999}]}, 'https://markets.newyorkfed.org/test')
        self.assertEqual(len(r['records']), 2)
        self.assertEqual(r['records'][1]['unit'], '十亿美元')

    def test_treasury_missing_yield_stays_absent_and_accepts_archive_headers(self):
        r = parse_real_yields('date,5 yr,10 yr,30 yr\n01/02/2003,1,2,\n', 'https://home.treasury.gov/test')
        self.assertEqual(len(r['records']), 2)
        self.assertTrue(all(x['date'] == '2003-01-02' for x in r['records']))

    def test_no_database_dependencies(self):
        code = '''
import importlib.abc,sys
class Guard(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path,target=None):
  if any(x in fullname.lower() for x in ('d1_client','sqlite','data_archive')): raise RuntimeError('Database forbidden')
sys.meta_path.insert(0,Guard())
import core.market_observation_sources,scripts.collect_macro_core
'''
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()

import copy
import json
import subprocess
import sys
import unittest
from core.estate_core_sources import EstateKVArchive, numeric, report_date, parse_prices, parse_activity, parse_land, parse_loans
from core.chengdu_public import parse_chengdu
from core.macro_core_kv import MemoryKV
from scripts.collect_estate_core import collection_exit_code


def html(title, body):
    return f'<title>{title}</title><div id="zoom">{body}</div>'


class EstateTests(unittest.TestCase):
    def test_degraded_source_is_visible_but_existing_snapshot_is_not_an_outage(self):
        report = {'sources': {'land': {'error': 'HTTP 502'}}}
        self.assertEqual(collection_exit_code(report, {'series': []}), 1)
        self.assertEqual(collection_exit_code(report, {'series': [{'group':'estate_land','latest':{'value':0}}]}), 0)

    def test_database_import_forbidden(self):
        code = """import importlib.abc,sys
class Block(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path,target=None):
  if any(s in fullname for s in ('d1_client','data_archive','sqlite')): raise RuntimeError('No database allowed')
sys.meta_path.insert(0,Block())
import scripts.collect_estate_core, core.chengdu_public
"""
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_never_becomes_zero(self):
        for value in [None, '', '--', 'NaN', 'Infinity', True]:
            with self.assertRaises(ValueError): numeric(value)
        self.assertEqual(numeric('0'), 0)

    def test_periods(self):
        self.assertEqual(report_date('2024年1—2月份'), '2024-02-29')
        self.assertEqual(report_date('2026年第三季度中国货币政策执行报告'), '2026-09-30')

    def test_full_70_cities_required_and_january_six_column_table(self):
        from core.estate_price_history import CITY_NAMES
        cities = ['成都', '西安'] + sorted(CITY_NAMES - {'成都', '西安', '襄樊'})
        rows = ''.join('<tr>' + ''.join(f'<td>{v}</td>' for c in cities[i:i+2] for v in [c, '100.1', '95.2']) + '</tr>' for i in range(0,70,2))
        doc = html('2026年1月份70个大中城市商品住宅销售价格变动情况', f'<p>新建商品住宅销售价格指数</p><table>{rows}</table><p>二手住宅销售价格指数</p><table>{rows}</table>')
        releases = list(parse_prices(doc, 'https://www.stats.gov.cn/test'))
        self.assertEqual(len(releases), 3)
        self.assertAlmostEqual(releases[0]['records'][0]['value'], -4.8)
        self.assertEqual(releases[0]['records'][1]['value'], 100)
        with self.assertRaises(ValueError): list(parse_prices(doc.replace('<td>成都</td>', '<td>西安</td>'), 'u'))

    def test_activity_no_invented_secondhand_and_same_url_different_groups(self):
        labels = ['新建商品房销售面积', '新建商品房销售额', '商品房待售面积', '房屋新开工面积',
                  '房屋竣工面积', '房地产开发企业到位资金', '定金及预收款', '个人按揭贷款']
        table = '<table>' + ''.join(f'<tr><td>{label}</td><td>100</td><td>-2</td></tr>' for label in labels) + '</table>'
        releases = list(parse_activity(html('2026年1—10月份全国房地产开发投资和销售情况', table), 'https://www.stats.gov.cn/a'))
        archive = EstateKVArchive(MemoryKV())
        for release in releases: archive.ingest(release)
        archive.publish()
        self.assertEqual(len(archive.manifest['documents']), 3)
        self.assertFalse(any('used_sales' in s['metric'] for s in archive.manifest['series']))
        self.assertTrue(all(s['id'].startswith('estate.kvcore.') for s in archive.manifest['series']))
        self.assertTrue(all(k.startswith('estate:core:v1:') or k == archive.key for k in archive.kv.writes))

    def test_land_flat_growth_is_explicit_zero(self):
        doc = html('2024年1-2月财政收支情况', '国有土地使用权出让收入5625亿元，与去年同期持平。')
        release = parse_land(doc, 'https://gks.mof.gov.cn/a')
        self.assertEqual([r['value'] for r in release['records']], [5625, 0])

    def test_loans_units_and_quarter(self):
        doc = html('2026年三季度金融机构贷款投向统计报告', '个人住房贷款余额35.91万亿元，同比下降4.1%。房地产开发贷款余额12.37万亿元，同比下降9.1%。')
        rows = parse_loans(doc, 'https://www.pbc.gov.cn/a')['records']
        self.assertAlmostEqual(rows[0]['value'], 359100)
        self.assertEqual(rows[0]['frequency'], 'quarterly')
        self.assertEqual(rows[0]['date'], '2026-09-30')

    def test_chengdu_citywide_date_residential_fields_only(self):
        item = {'region_type':'全市', 'dated':'2026-11-25', 'spf_area':20, 'clf_area':30,
                'spf_countnum':1, 'clf_countnum':2, 'spf_totalarea':999}
        records, date = parse_chengdu([item])
        self.assertEqual(date, '2026-11-25')
        self.assertEqual(records[2]['value'], 20)
        for change in [{'region_type':'中心城区'}, {'dated':None}, {'spf_area':None}, {'clf_countnum':1.2}]:
            with self.assertRaises((ValueError, TypeError)): parse_chengdu([{**item, **change}])

    def test_retained_source_does_not_remove_history(self):
        kv = MemoryKV(); archive = EstateKVArchive(kv)
        release = parse_land(html('2024年1-2月财政收支情况', '国有土地使用权出让收入5625亿元，与去年同期持平。'), 'https://gks.mof.gov.cn/a')
        archive.ingest(release); archive.publish()
        old = copy.deepcopy(archive.manifest['series'])
        update = EstateKVArchive(kv); update.source_status('estate_land', 'HTTP 403'); update.publish()
        self.assertEqual(update.manifest['series'], old)
        self.assertEqual(update.manifest['sources']['estate_land']['status'], 'retained')


if __name__ == '__main__': unittest.main()

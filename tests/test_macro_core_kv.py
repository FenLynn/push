import copy
import io
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from core.macro_core_kv import KEY, MacroKVArchive, MemoryKV
from core.macro_core_sources import parse_omo, parse_credit, parse_profit, parse_safe_workbook, period


def release(value=10, year='2026', date=None):
    return {'group': 'creditstructure', 'source': '央行', 'url': f'https://www.pbc.gov.cn/report/{year}',
            'text': f'官方值 {value}', 'schema': 'test-v1', 'publishedDate': f'{year}-12-01', 'publishedAt': None,
            'records': [{'date': date or f'{year}-10-31', 'metric': 'household_long_ytd', 'label': '住户中长期累计',
                         'value': value, 'unit': '亿元', 'frequency': 'monthly'}]}


def html(title, body):
    return f'<html><title>{title}</title><p>2026-12-02 09:20:30</p><div id="zoom">{body}</div></html>'


class MacroKVTests(unittest.TestCase):
    def test_no_sql_import_even_for_entrypoint(self):
        code = """
import importlib.abc,sys
class Block(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path,target=None):
  if any(x in fullname.lower() for x in ('d1_client','data_archive','sqlite','finance_funding')):
   raise RuntimeError('Database forbidden')
sys.meta_path.insert(0,Block())
import core.macro_core_kv, core.macro_core_sources, scripts.collect_macro_core
"""
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_append_versions_keep_first_seen_and_unchanged_runs_do_not_add_versions(self):
        kv = MemoryKV()
        first = MacroKVArchive(kv, '2026-12-02T00:00:00+00:00')
        first.ingest(release()); first.publish()
        manifest1 = json.loads(kv.values[KEY])
        original_key = next(iter(manifest1['parts'].values()))['key']
        original_shard = kv.values[original_key]
        unchanged = MacroKVArchive(kv, '2026-12-03T00:00:00+00:00')
        write_count = len(kv.writes)
        unchanged.ingest(release()); result = unchanged.publish()
        self.assertEqual(result['newReleaseVersions'], 0)
        self.assertEqual(kv.writes[write_count:], [KEY], 'Only the check-status manifest changes on an unchanged run')
        self.assertTrue(all(key == KEY or key.startswith('macro:core:v1:') for key in kv.writes))
        revised = MacroKVArchive(kv, '2026-12-04T00:00:00+00:00')
        revised.ingest(release(12)); revised.publish()
        point = revised.manifest['series'][0]['latest']
        self.assertEqual(point['value'], 12)
        self.assertEqual(point['revisions'][0]['value'], 10)
        self.assertEqual(point['firstSeenAt'], '2026-12-02T00:00:00+00:00')
        self.assertIsNone(point['publishedAt'])
        self.assertEqual(kv.values[original_key], original_shard, 'Historical shard is immutable')

    def test_failure_before_manifest_preserves_previous_snapshot(self):
        kv = MemoryKV(); initial = MacroKVArchive(kv); initial.ingest(release()); initial.publish()
        old = kv.values[KEY]
        update = MacroKVArchive(kv); update.ingest(release(12))
        kv.put = lambda key, value: {'success': False}
        with self.assertRaises(RuntimeError): update.publish()
        self.assertEqual(kv.values[KEY], old)

    def test_reverted_source_content_keeps_each_release_immutable_and_acyclic(self):
        kv = MemoryKV(); a = MacroKVArchive(kv, '2026-12-01T00:00:00+00:00')
        a.ingest(release(10)); a.publish()
        first_key = next(iter(a.manifest['documents'].values()))['key']
        first_document = kv.values[first_key]
        b = MacroKVArchive(kv, '2026-12-02T00:00:00+00:00'); b.ingest(release(12)); b.publish()
        second_key = next(iter(b.manifest['documents'].values()))['key']
        c = MacroKVArchive(kv, '2026-12-03T00:00:00+00:00'); c.ingest(release(10)); c.publish()
        third_key = next(iter(c.manifest['documents'].values()))['key']
        self.assertEqual(len({first_key, second_key, third_key}), 3)
        self.assertEqual(kv.values[first_key], first_document)
        self.assertEqual(json.loads(kv.values[third_key])['previousVersion'], second_key)
        self.assertEqual(json.loads(kv.values[second_key])['previousVersion'], first_key)
        self.assertIsNone(json.loads(kv.values[first_key])['previousVersion'])

    def test_unit_change_cannot_hide_at_a_new_year_boundary(self):
        kv = MemoryKV(); a = MacroKVArchive(kv); a.ingest(release(10, '2025')); a.publish()
        b = MacroKVArchive(kv); changed = release(10, '2026'); changed['records'][0]['unit'] = '万亿元'
        with self.assertRaises(ValueError): b.ingest(changed)

    def test_failed_read_never_becomes_empty_archive_and_missing_shards_fail_closed(self):
        kv = MemoryKV(); a = MacroKVArchive(kv); a.ingest(release()); a.publish()
        ref = next(iter(a.manifest['parts'].values()))['key']; del kv.values[ref]
        b = MacroKVArchive(kv)
        with self.assertRaises(RuntimeError): b.ingest(release(14))
        kv.get = lambda key: {'success': False, 'error': 'HTTP 503'}
        with self.assertRaises(RuntimeError): MacroKVArchive(kv)

    def test_zero_negative_and_multi_year_values_are_preserved(self):
        kv = MemoryKV(); a = MacroKVArchive(kv)
        a.ingest(release(0, '2025')); a.ingest(release(-5)); a.publish()
        self.assertEqual(len(a.manifest['parts']), 2)
        self.assertEqual(a.manifest['series'][0]['latest']['value'], -5)
        self.assertEqual(a.manifest['series'][0]['previous']['value'], 0)
        b = copy.deepcopy(release()); b['records'][0]['value'] = None
        with self.assertRaises(ValueError): a.ingest(b)

    def test_concurrent_writer_is_not_overwritten(self):
        kv = MemoryKV(); a = MacroKVArchive(kv); a.ingest(release())
        kv.values[KEY] = json.dumps({'revision': 'another-writer'})
        with patch('core.macro_core_kv.time.sleep'), self.assertRaises(RuntimeError): a.publish()
        self.assertEqual(json.loads(kv.values[KEY])['revision'], 'another-writer')

    def test_conflict_rebases_original_releases_and_preserves_other_years_and_checkpoints(self):
        kv = MemoryKV()
        older = MacroKVArchive(kv, '2026-12-04T01:00:00Z'); older.ingest(release(8, '2025'))
        older.manifest['historyImports'] = {'ours': 'verified-source-hash'}
        newer = MacroKVArchive(kv, '2026-12-04T02:00:00Z'); newer.ingest(release(12)); newer.publish()
        with patch('core.macro_core_kv.time.sleep'):
            result = older.publish()
        self.assertEqual(result['conflictRetries'], 1)
        self.assertEqual(older.manifest['series'][0]['count'], 2)
        self.assertEqual(older.manifest['series'][0]['latest']['value'], 12)
        self.assertEqual(older.manifest['series'][0]['previous']['value'], 8)
        self.assertEqual(older.manifest['historyImports']['ours'], 'verified-source-hash')
        self.assertGreater(older.manifest['generation'], newer.manifest['generation'])
        self.assertGreaterEqual(older.manifest['generatedAt'], newer.manifest['generatedAt'])

    def test_rebase_cannot_revert_newer_same_document_snapshot_or_source_status(self):
        kv = MemoryKV()
        older = MacroKVArchive(kv, '2026-12-04T01:00:00Z'); older.ingest(release(8)); older.source_status('creditstructure', 'old failure')
        newer = MacroKVArchive(kv, '2026-12-04T02:00:00Z'); newer.ingest(release(12)); newer.source_status('creditstructure'); newer.publish()
        with patch('core.macro_core_kv.time.sleep'):
            older.publish()
        self.assertEqual(older.manifest['series'][0]['latest']['value'], 12)
        self.assertEqual(older.manifest['sources']['creditstructure']['status'], 'ok')
        self.assertEqual(older.manifest['documents'], newer.manifest['documents'])

    def test_stale_manifest_is_retried_but_never_used_as_a_rebase(self):
        kv = MemoryKV(); initial = MacroKVArchive(kv, '2026-12-03T00:00:00Z')
        initial.ingest(release(6, '2025')); initial.publish(); stale = kv.values[KEY]
        new = MacroKVArchive(kv, '2026-12-04T00:00:00Z'); new.ingest(release(10)); new.publish()
        update = MacroKVArchive(kv, '2026-12-04T03:00:00Z'); update.ingest(release(14))
        get, reads = kv.get, []
        def delayed(key):
            if key == KEY:
                reads.append(key)
                if len(reads) <= 2: return {'success': True, 'value': stale}
            return get(key)
        kv.get = delayed
        with patch('core.macro_core_kv.time.sleep'):
            result = update.publish()
        self.assertEqual(result['conflictRetries'], 1)
        self.assertEqual(update.manifest['series'][0]['count'], 2)
        self.assertEqual(update.manifest['series'][0]['latest']['value'], 14)

    def test_quota_failure_is_not_retried_as_a_manifest_conflict(self):
        kv = MemoryKV(); archive = MacroKVArchive(kv); archive.ingest(release())
        kv.put_many = lambda _: {'success': False, 'error': 'free usage limit'}
        with patch('core.macro_core_kv.time.sleep') as wait, self.assertRaises(RuntimeError): archive.publish()
        wait.assert_not_called()
        self.assertNotIn(KEY, kv.values)

    def test_repeated_conflicts_stop_at_bound_without_overwriting_current_manifest(self):
        kv = MemoryKV(); seed = MacroKVArchive(kv); seed.ingest(release()); seed.publish()
        archive = MacroKVArchive(kv); archive.ingest(release(14)); writes = len(kv.writes)
        get = kv.get
        def always_changed(key):
            if key == KEY:
                value = json.loads(kv.values[KEY])
                value['generation'] += 1
                value['revision'] = str(value['generation'])
                kv.values[KEY] = json.dumps(value)
            return get(key)
        kv.get = always_changed
        with patch('core.macro_core_kv.time.sleep') as wait, self.assertRaisesRegex(RuntimeError, 'rebase required'):
            archive.publish()
        self.assertEqual(wait.call_count, 2)
        self.assertNotIn(KEY, kv.writes[writes:])

    def test_invalid_release_does_not_partially_mutate_archive(self):
        kv = MemoryKV(); a = MacroKVArchive(kv); a.ingest(release()); a.publish()
        manifest, pending = copy.deepcopy(a.manifest), copy.deepcopy(a.pending)
        invalid = release(20)
        invalid['records'].append({**invalid['records'][0], 'metric': 'enterprise_long_ytd', 'value': None})
        with self.assertRaises(ValueError): a.ingest(invalid)
        self.assertEqual(a.manifest, manifest)
        self.assertEqual(a.pending, pending)

    def test_omo_accepts_actual_winning_amount_not_bid_and_does_not_invent_maturity(self):
        value = parse_omo(html('公告', '2026年12月2日开展逆回购操作<table><tr><td>隔夜</td><td>1.25%</td><td>8000亿元</td><td>7060亿元</td></tr></table>'), 'https://www.pbc.gov.cn/a')
        self.assertEqual(value['records'][0]['value'], 7060)
        self.assertEqual(value['records'][1]['value'], 1.25)
        self.assertFalse(any('maturing' in row['metric'] for row in value['records']))

    def test_credit_signs_units_and_accumulated_basis_are_explicit(self):
        value = parse_credit(html('2026年10月金融统计数据报告', '前十个月人民币贷款增加11.42万亿元。分部门看，住户贷款减少1.46万亿元，其中，短期贷款减少1.41万亿元，中长期贷款减少501亿元；企（事）业单位贷款增加12.39万亿元，其中，短期贷款增加4.65万亿元，中长期贷款增加6.69万亿元，票据融资增加9283亿元；非银行业金融机构贷款减少2395亿元。政府债券净融资11.49万亿元。'), 'https://www.pbc.gov.cn/a')
        points = {r['metric']: r['value'] for r in value['records']}
        self.assertEqual(points['household_short_ytd'], -14100)
        self.assertEqual(points['household_long_ytd'], -501)
        self.assertEqual(points['enterprise_long_ytd'], 66900)
        self.assertEqual(points['government_bond_ytd'], 114900)
        self.assertTrue(all('年内' in r['label'] for r in value['records']))
        self.assertEqual(period('2026年前三季度金融统计数据报告'), '2026-09-30')

    def test_old_monthly_credit_cannot_contaminate_cumulative_series(self):
        body = '当月人民币贷款增加1.02万亿元。分部门看，住户部门贷款增加2119亿元，其中，短期贷款增加255亿元，中长期贷款增加1864亿元；非金融企业及机关团体贷款增加9296亿元，其中，短期贷款增加3489亿元，中长期贷款增加5036亿元，票据融资增加400亿元；非银行业金融机构贷款增加50亿元。'
        with self.assertRaisesRegex(ValueError, 'not year-to-date'):
            parse_credit(html('2015年2月金融统计数据报告', body), 'https://www.pbc.gov.cn/a')
        result = parse_credit(html('2015年一季度金融统计数据报告', body.replace('当月人民币', '一季度人民币')), 'https://www.pbc.gov.cn/a')
        self.assertEqual(result['schema'], 'official-credit-ytd-v2')
        self.assertEqual(result['records'][0]['value'], 255)

    def test_profit_keeps_official_units_and_missing_historic_fields_absent(self):
        body = '全国规模以上工业企业实现利润总额67373.6亿元，同比增长16.0%。营业收入利润率为5.69%。产成品存货7.54万亿元，应收账款30.45万亿元。产成品存货周转天数为21.2天；应收账款平均回收期为72.2天。'
        data = parse_profit(html('2026年1—10月份全国规模以上工业企业利润增长16.0%', body), 'https://www.stats.gov.cn/a')
        self.assertEqual(data['records'][2]['value'], 75400)
        self.assertEqual(data['records'][-1]['value'], 16)
        older = parse_profit(html('2026年1—10月份全国规模以上工业企业利润', body.replace('72.2天', '未公布')), 'https://www.stats.gov.cn/a')
        self.assertNotIn('receivable_days', [r['metric'] for r in older['records']])
        self.assertIn('inventory', [r['metric'] for r in older['records']])

    def test_safe_monthly_workbook_preserves_zero_and_signed_balances(self):
        import pandas as pd
        def workbook(unit='亿元人民币', duplicate=False):
            frame = pd.DataFrame([
                ['银行结售汇', None, None], [unit, None, None],
                ['项目', pd.Timestamp('2025-12-01'), pd.Timestamp('2025-12-01' if duplicate else '2026-01-01')],
                ['一、结汇', 0, 120], ['二、售汇', 50, 100]])
            stream = io.BytesIO()
            with pd.ExcelWriter(stream, engine='openpyxl') as writer:
                frame.to_excel(writer, sheet_name='人民币月度', index=False, header=False)
            return stream.getvalue()
        data = parse_safe_workbook(workbook(), 'settlement', 'https://www.safe.gov.cn/a.xlsx', '2026-02-15')
        values = {(r['metric'], r['date']): r['value'] for r in data['records']}
        self.assertEqual(values[('settlement_in', '2025-12-31')], 0)
        self.assertEqual(values[('settlement_balance', '2025-12-31')], -50)
        self.assertEqual(values[('settlement_balance', '2026-01-31')], 20)
        self.assertIsNone(data['publishedAt'])
        self.assertEqual(len(data['records']), 6)
        with self.assertRaises(ValueError): parse_safe_workbook(workbook('亿美元'), 'settlement', 'https://www.safe.gov.cn/a', None)
        with self.assertRaises(ValueError): parse_safe_workbook(workbook(duplicate=True), 'settlement', 'https://www.safe.gov.cn/a', None)


if __name__ == '__main__': unittest.main()

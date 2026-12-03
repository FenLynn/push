import copy
import importlib.abc
import subprocess
import sys
import unittest

from core.macro_core_kv import MacroKVArchive, MemoryKV
from scripts.backfill_macro_history import replay, validate_release, bundle_releases
from tests.test_pig_history_source import cells
from core.pig_history_source import parse_pig_history


class BackfillTests(unittest.TestCase):
    def test_incremental_replay_is_bounded_and_idempotent(self):
        data = parse_pig_history({'data': [cells('2015-01-05'), cells('2026-11-30')]})
        kv = MemoryKV(); first = MacroKVArchive(kv)
        report = replay(first, [data], 1); self.assertEqual(report['acceptedThisRun'], 1)
        first.publish()
        second = MacroKVArchive(kv)
        self.assertEqual(replay(second, [data], 1)['acceptedThisRun'], 0)
        bad = copy.deepcopy(data); bad['records'][0]['value'] = 99
        with self.assertRaises(ValueError): validate_release(bad)

    def test_legacy_monthly_credit_cache_is_rejected_not_replayed_as_cumulative(self):
        rejected = {'group': 'creditstructure', 'schema': 'official-macro-v1', 'url': 'https://www.pbc.gov.cn/old', 'records': []}
        report = replay(MacroKVArchive(MemoryKV()), [rejected], 10)
        self.assertEqual(report['acceptedThisRun'], 0); self.assertEqual(len(report['rejected']), 1)

    def test_bundling_keeps_each_point_source_and_cannot_overwrite_a_newer_publication(self):
        release = parse_pig_history({'data': [cells('2015-01-05')]})
        release['publishedDate'] = '2026-12-03'
        kv = MemoryKV(); first = MacroKVArchive(kv)
        first.ingest(release); first.publish()
        old = copy.deepcopy(release); old['publishedDate'] = '2026-12-01'; old['records'][0]['value'] = 1
        second = MacroKVArchive(kv)
        second.ingest(bundle_releases('pig', [old])); second.publish()
        point = second.manifest['series'][0]['latest']
        original = first.manifest['series'][0]['latest']
        self.assertEqual(point['value'], original['value'])
        self.assertEqual(point['sourceUrl'], release['url'])
        self.assertEqual(point['publishedDate'], '2026-12-03')
        bundle = bundle_releases('pig', [release])
        self.assertEqual(bundle['origins'], [release])
        self.assertTrue(all(r['sourceUrl'] == release['url'] for r in bundle['records']))
        revised_text = copy.deepcopy(release); revised_text['text'] += ' source footnote'
        self.assertNotEqual(bundle['text'], bundle_releases('pig', [revised_text])['text'])

    def test_entrypoint_imports_no_sql_or_legacy_finance_modules(self):
        code = '''
import importlib.abc,sys
class Block(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path,target=None):
  if any(x in fullname for x in ('d1_client','data_archive','sqlite','sources.finance')):raise RuntimeError('Database forbidden')
sys.meta_path.insert(0,Block())
import scripts.backfill_macro_history,scripts.audit_macro_history,core.pig_history_source
'''
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_quota_retry_reuses_staged_provenance_and_does_not_rewrite_immutable_objects(self):
        import json
        data = parse_pig_history({'data': [cells('2015-01-05'), cells('2026-11-30')]})
        kv = MemoryKV(); first = MacroKVArchive(kv, '2026-12-03T00:00:00Z')
        replay(first, [data], 1)
        def partial(items):
            key, value = items[0]; kv.values[key] = value
            return {'success': False, 'error': 'free usage limit'}
        kv.put_many = partial
        with self.assertRaises(RuntimeError): first.publish()
        old = dict(kv.values)
        second = MacroKVArchive(kv, '2026-12-04T00:00:00Z'); replay(second, [data], 1)
        kv.get_many = lambda keys: {'success': True, 'values': {key: kv.values.get(key) for key in keys}}
        kv.put_many = lambda items: (kv.values.update(dict(items)) or {'success': True})
        second.publish()
        for key, value in old.items(): self.assertEqual(kv.values[key], value)
        self.assertTrue(any(point['firstSeenAt'] == '2026-12-03T00:00:00Z'
            for shard in second.shards.values() for row in shard['series'].values() for point in row['points'].values()))

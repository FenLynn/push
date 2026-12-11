import copy
import io
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import yaml
from core.chengdu_public import parse_chengdu, PUBLIC_PAGE
from core.estate_core_sources import EstateKVArchive
from core.macro_core_kv import MemoryKV
from scripts.collect_estate_core import main


def release(date='2024-10-02', count=170, area=20392.94, status='intraday'):
    records, _ = parse_chengdu([{'region_type': '全市', 'dated': date,
        'spf_countnum': count, 'clf_countnum': 927, 'spf_area': area, 'clf_area': 83936.15}])
    for record in records:
        record.update(sourceName='成都市住建公开日成交（全市住宅）', observationStatus=status)
    return {'group': 'estate_chengdu_transactions', 'url': PUBLIC_PAGE,
            'title': f'成都市{date}全市住宅成交', 'text': str(records),
            'schema': 'chengdu-citywide-residential-v1', 'source': 'official',
            'records': records, 'publishedDate': None, 'publishedAt': None}


class EveningArchiveTests(unittest.TestCase):
    def test_existing_scheduler_owns_evening_checks_and_finance_skips_chengdu(self):
        root = Path(__file__).resolve().parents[1]
        workflow = yaml.safe_load((root / '.github/workflows/estate-core-kv.yml').read_text(encoding='utf-8'))
        events = workflow.get('on', workflow.get(True))
        self.assertNotIn('schedule', events)
        self.assertIn('workflow_dispatch', events)
        self.assertIn('nightly_slot', events['workflow_dispatch']['inputs'])
        self.assertFalse(workflow['concurrency']['cancel-in-progress'])
        self.assertIn('skip_chengdu', events['workflow_call']['inputs'])
        steps = workflow['jobs']['collect']['steps']
        readback = next(step for step in steps if '--expected-audit' in step.get('run', ''))
        self.assertIn('inputs.nightly_slot', readback['if'])
        self.assertIn('inputs.verify_relay', readback['if'])
        writer = next(step for step in steps if 'collect_estate_core.py' in step.get('run', ''))
        self.assertIn('inputs.nightly_slot', writer['env']['VERIFY_KV'])
        self.assertIn('inputs.verify_relay', writer['env']['VERIFY_KV'])
        self.assertNotIn('CHENGDU_SCHEDULE', workflow['jobs']['collect']['env'])
        receipt = next(step for step in steps if 'chengdu_nightly_slot.py --complete' in step.get('run', ''))
        self.assertIn('inputs.nightly_slot', receipt['if'])
        finance = yaml.safe_load((root / '.github/workflows/finance.yml').read_text(encoding='utf-8'))
        self.assertTrue(finance['jobs']['estate-core-kv']['with']['skip_chengdu'])

    def test_second_unchanged_check_does_not_create_duplicate_snapshot_or_day(self):
        kv = MemoryKV()
        a = EstateKVArchive(kv, now='2026-12-07T13:17:00+00:00')
        a.ingest(release()); a.publish()
        old_values = copy.deepcopy(kv.values)
        old_writes = len(kv.writes)
        b = EstateKVArchive(kv, now='2026-12-07T15:17:00+00:00')
        b.ingest(release())
        b.source_status('estate_chengdu_transactions', None)
        result = b.publish()
        self.assertEqual(result['changed'], 0)
        self.assertEqual(result['newReleaseVersions'], 0)
        self.assertEqual(set(kv.values), set(old_values))
        self.assertEqual(kv.writes[old_writes:], ['dashboard:estate-core:v1'])
        self.assertEqual({k: v for k, v in kv.values.items() if k != b.key},
                         {k: v for k, v in old_values.items() if k != b.key})
        self.assertTrue(all(row['count'] == 1 for row in b.manifest['series']))

    def test_later_real_revision_is_not_lost_even_when_value_decreases(self):
        kv = MemoryKV()
        a = EstateKVArchive(kv, now='2026-12-07T13:17:00+00:00')
        a.ingest(release()); a.publish()
        old_keys = set(kv.values)
        b = EstateKVArchive(kv, now='2026-12-07T15:17:00+00:00')
        b.ingest(release(count=169, area=20280.44)); b.publish()
        self.assertTrue(old_keys <= set(kv.values))
        series = {row['metric']: row for row in b.manifest['series']}
        self.assertEqual(series['newhome_count']['latest']['value'], 169)
        self.assertEqual(series['newhome_count']['latest']['revisions'][-1]['value'], 170)
        self.assertTrue(all(row['count'] == 1 for row in series.values()))
        # The next official date cannot erase yesterday once the upstream rolls.
        c = EstateKVArchive(kv, now='2026-12-08T13:17:00+00:00')
        c.ingest(release(date='2024-10-03', count=180)); c.publish()
        points = c.shard('estate_chengdu_transactions', 2024)['series'][
            'estate.kvcore.estate_chengdu_transactions.newhome_count']['points']
        self.assertEqual(set(points), {'2024-10-02', '2024-10-03'})
        self.assertEqual(points['2024-10-02']['value'], 169)
        self.assertFalse(any('expiration' in text or '"ttl"' in text for text in kv.values.values()))

    def test_shared_finance_skip_does_not_query_or_overwrite_chengdu_health(self):
        kv = MemoryKV(); archive = EstateKVArchive(kv)
        archive.ingest(release())
        archive.source_status('estate_chengdu_transactions', None); archive.publish()
        health = copy.deepcopy(archive.manifest['sources']['estate_chengdu_transactions'])
        before = copy.deepcopy(archive.shard('estate_chengdu_transactions', 2024))
        client = Mock(); client.collect.return_value = []
        output = io.StringIO()
        with patch('sys.argv', ['collect', '--dry-run', '--source', 'all', '--skip-chengdu']), \
             patch('scripts.collect_estate_core.EstateKVArchive', return_value=archive), \
             patch('scripts.collect_estate_core.EstateClient', return_value=client), patch('sys.stdout', output):
            main()
        self.assertEqual([call.args[0] for call in client.collect.call_args_list], ['nbs', 'land', 'credit'])
        self.assertEqual(archive.manifest['sources']['estate_chengdu_transactions'], health)
        self.assertEqual(archive.shard('estate_chengdu_transactions', 2024), before)
        self.assertNotIn('chengdu', json.loads(output.getvalue().splitlines()[-1])['sources'])

    def test_skip_cannot_silently_disable_an_explicit_chengdu_run(self):
        with patch('sys.argv', ['collect', '--source', 'chengdu', '--skip-chengdu']), \
             patch('sys.stderr', io.StringIO()), patch('scripts.collect_estate_core.EstateClient') as client:
            with self.assertRaises(SystemExit) as error:
                main()
        self.assertEqual(error.exception.code, 2)
        client.assert_not_called()


if __name__ == '__main__':
    unittest.main()

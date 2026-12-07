import datetime as dt
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml
from core.macro_core_kv import MemoryKV
from scripts.chengdu_nightly_slot import CST, PREFIX, complete, main, needs_collection, resolve_slot


class NightlySlotTests(unittest.TestCase):
    def test_native_and_vps_resolve_same_slot_without_using_host_timezone(self):
        now = dt.datetime(2026, 12, 7, 13, 27, tzinfo=dt.timezone.utc)
        self.assertEqual(resolve_slot('schedule', cron='17 13 * * *', now=now), '2026-12-07/21')
        self.assertEqual(resolve_slot('workflow_dispatch', '2026-12-07/21', now=now), '2026-12-07/21')
        now += dt.timedelta(hours=2)
        self.assertEqual(resolve_slot('schedule', cron='17 15 * * *', now=now), '2026-12-07/23')

    def test_early_old_or_malformed_slots_fail_before_querying_source(self):
        now = dt.datetime(2026, 12, 7, 23, 27, tzinfo=CST)
        for value in ('2026-12-06/23', '2026-12-08/23', '2026-12-07/21',
                      '2026-12-07/22', '2026-12-07/23\nINJECT=1', '2026-02-30/23'):
            with self.subTest(slot=value), self.assertRaises(ValueError):
                resolve_slot('workflow_dispatch', value, now=now)
        with self.assertRaises(ValueError):
            resolve_slot('schedule', cron='17 15 * * *', now=now + dt.timedelta(hours=1))
        with self.assertRaises(ValueError):
            resolve_slot('push', '2026-12-07/23', now=now)

    def test_ordinary_manual_and_finance_calls_have_no_slot_or_kv_read(self):
        for event in ('workflow_dispatch', 'workflow_call', 'push'):
            self.assertEqual(resolve_slot(event), '')
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'out'
            with patch.dict(os.environ, {'GITHUB_EVENT_NAME': 'push', 'CHENGDU_NIGHTLY_SLOT': '',
                                        'GITHUB_OUTPUT': str(target)}), patch('sys.stdout', io.StringIO()), \
                 patch('sys.argv', ['chengdu_nightly_slot.py']):
                main()
            self.assertEqual(target.read_text(encoding='utf-8'), 'needed=true\n')

    def test_success_only_receipt_deduplicates_and_keeps_both_evening_slots(self):
        kv, slot = MemoryKV(), '2026-12-07/21'
        self.assertTrue(needs_collection(kv, slot))
        with patch('scripts.verify_chengdu_relay.published_observations', return_value=([], '2026-12-07')):
            self.assertTrue(complete(kv, slot, {}, '12345'))
            self.assertFalse(needs_collection(kv, slot))
            before = kv.writes[:]
            self.assertFalse(complete(kv, slot, {}, '54321'))
            self.assertEqual(before, kv.writes)
            self.assertTrue(needs_collection(kv, '2026-12-07/23'))
            complete(kv, '2026-12-07/23', {}, '67890')
        self.assertEqual(set(kv.values), {PREFIX + '2026-12'})
        slots = json.loads(kv.values[PREFIX + '2026-12'])['slots']
        self.assertEqual(set(slots), {slot, '2026-12-07/23'})
        self.assertEqual(slots[slot]['runId'], '12345')
        self.assertNotIn('expiration', str(kv.values))

    def test_failed_audit_or_yesterday_never_marks_today_completed(self):
        kv, slot = MemoryKV(), '2026-12-07/23'
        for outcome in (ValueError('bad audit'), ([], '2026-12-06')):
            options = {'side_effect': outcome} if isinstance(outcome, Exception) else {'return_value': outcome}
            with patch('scripts.verify_chengdu_relay.published_observations', **options), self.assertRaises(ValueError):
                complete(kv, slot, {}, '12345')
            self.assertTrue(needs_collection(kv, slot))
            self.assertEqual(kv.writes, [])

    def test_kv_errors_or_corrupt_receipt_fail_closed_not_silent_success(self):
        class BrokenKV(MemoryKV):
            def get(self, key):
                return {'success': False, 'error': 'HTTP 503'}
        with self.assertRaises(RuntimeError):
            needs_collection(BrokenKV(), '2026-12-07/23')
        kv = MemoryKV()
        for data in ({'version': 2, 'slots': {}}, {'version': 1, 'slots': []},
                     {'version': 1, 'slots': {'2026-12-07/23': {'sourceDate': '2026-12-06'}}}):
            kv.values[PREFIX + '2026-12'] = json.dumps(data)
            with self.assertRaises(ValueError):
                needs_collection(kv, '2026-12-07/23')

    def test_receipt_write_failure_is_not_success(self):
        kv = MemoryKV()
        with patch.object(kv, 'put', return_value={'success': False}), \
             patch('scripts.verify_chengdu_relay.published_observations', return_value=([], '2026-12-07')):
            with self.assertRaises(RuntimeError):
                complete(kv, '2026-12-07/23', {}, '12345')
        self.assertTrue(needs_collection(kv, '2026-12-07/23'))

    def test_workflow_receipt_is_after_readback_and_not_always_or_continue_on_error(self):
        root = Path(__file__).resolve().parents[1]
        workflow = yaml.safe_load((root / '.github/workflows/estate-core-kv.yml').read_text(encoding='utf-8'))
        events = workflow.get('on', workflow.get(True))
        self.assertIn('nightly_slot', events['workflow_dispatch']['inputs'])
        self.assertEqual(workflow['concurrency']['group'], 'estate-core-kv-single-writer')
        steps = workflow['jobs']['collect']['steps']
        guard = next(i for i, s in enumerate(steps) if s.get('id') == 'nightly')
        writer = next(i for i, s in enumerate(steps) if 'collect_estate_core.py' in s.get('run', ''))
        verify = next(i for i, s in enumerate(steps) if '--check-kv --expected-audit' in s.get('run', ''))
        receipt = next(i for i, s in enumerate(steps) if 'chengdu_nightly_slot.py --complete' in s.get('run', ''))
        self.assertLess(guard, writer); self.assertLess(writer, verify); self.assertLess(verify, receipt)
        for index in (writer, verify, receipt):
            self.assertIn("steps.nightly.outputs.needed == 'true'", steps[index]['if'])
            self.assertNotIn('always()', steps[index]['if'])
            self.assertFalse(steps[index].get('continue-on-error'))


if __name__ == '__main__':
    unittest.main()

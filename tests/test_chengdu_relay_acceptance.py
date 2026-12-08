import copy
import os
import unittest
from unittest.mock import Mock, patch

from core.chengdu_public import PUBLIC_PAGE, RELAY_BASE, parse_chengdu
from core.estate_core_sources import EstateKVArchive
from core.macro_core_kv import MemoryKV
from scripts.verify_chengdu_relay import verify_kv, verify_relay, published_observations

ROWS = [{'region_type': '全市', 'dated': '2026-12-06', 'spf_countnum': 34,
         'clf_countnum': 0, 'spf_area': 4023.41, 'clf_area': 0}]


class AcceptanceTests(unittest.TestCase):
    def archive(self):
        kv = MemoryKV()
        records, date = parse_chengdu(ROWS)
        archive = EstateKVArchive(kv)
        archive.ingest({'group': 'estate_chengdu_transactions', 'url': PUBLIC_PAGE,
                        'title': 'official', 'text': str(ROWS), 'schema': 'chengdu-citywide-residential-v1',
                        'source': 'official', 'records': records})
        archive.source_status('estate_chengdu_transactions', None)
        archive.manifest['sources']['estate_chengdu_transactions']['channels'] = {
            'official': {'status': 'ok', 'transport': 'vps_relay', 'date': date}}
        archive.publish()
        return kv, records, date

    def test_readback_requires_exact_source_values_date_unit_and_transport(self):
        kv, records, date = self.archive()
        before = copy.deepcopy(kv.values)
        writes = len(kv.writes)
        verify_kv(kv, records, date)
        self.assertEqual(kv.values, before)
        self.assertEqual(len(kv.writes), writes)
        altered = copy.deepcopy(records)
        altered[0]['value'] += 1
        with patch('scripts.verify_chengdu_relay.time.sleep') as sleep:
            with self.assertRaisesRegex(ValueError, 'missing/mismatched'):
                verify_kv(kv, altered, date)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [10, 20, 40])
        self.assertEqual(kv.values, before)

    def test_fresh_publication_can_wait_out_stale_kv_without_requery_or_rewrite(self):
        kv, records, date = self.archive()
        before = copy.deepcopy(kv.values)
        original_get = kv.get
        reads = []
        def stale_first_three(key):
            if key == 'dashboard:estate-core:v1':
                reads.append(key)
                if len(reads) <= 3:
                    return {'success': False, 'error': 'not found'}
            return original_get(key)
        with patch.object(kv, 'get', side_effect=stale_first_three), \
             patch('scripts.verify_chengdu_relay.time.sleep') as sleep, \
             patch('scripts.verify_chengdu_relay.fetch_chengdu', side_effect=AssertionError('no source replay')):
            verify_kv(kv, records, date)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [10, 20, 40])
        self.assertEqual(kv.values, before)

    def test_successful_direct_archive_cannot_claim_relay_acceptance(self):
        kv, records, date = self.archive()
        archive = EstateKVArchive(kv)
        archive.source_status('estate_chengdu_transactions', None)
        archive.manifest['sources']['estate_chengdu_transactions']['channels'] = {
            'official': {'status': 'ok', 'transport': 'direct', 'date': date}}
        archive.publish()
        with patch('scripts.verify_chengdu_relay.time.sleep'):
            with self.assertRaisesRegex(ValueError, 'does not confirm'):
                verify_kv(kv, records, date)

    def test_guard_failure_stops_before_official_query(self):
        session = Mock()
        session.request.return_value.status_code = 200
        with patch.dict(os.environ, {'CHENGDU_RELAY_BASE_URL': RELAY_BASE, 'CHENGDU_RELAY_SECRET': 'test'}):
            with patch('scripts.verify_chengdu_relay.fetch_chengdu') as fetch:
                with self.assertRaisesRegex(ValueError, 'guard failed'):
                    verify_relay(session)
        fetch.assert_not_called()
        self.assertFalse(session.request.call_args.kwargs['allow_redirects'])

    def bundle(self):
        kv, records, date = self.archive()
        archive = EstateKVArchive(kv)
        archive.shard('estate_chengdu_transactions', 2026)
        return {'report': {'storage': 'kv', 'dryRun': False, 'sources': {'chengdu': {
            'releases': 1, 'error': None, 'channels': {'official': {
                'status': 'ok', 'date': date, 'transport': 'vps_relay'}}}}},
                'shards': archive.shards}, kv, records, date

    def test_published_snapshot_is_exact_and_not_a_new_live_query(self):
        bundle, kv, expected, date = self.bundle()
        with patch('scripts.verify_chengdu_relay.fetch_chengdu', side_effect=AssertionError('must not requery intraday source')):
            records, actual_date = published_observations(bundle)
            verify_kv(kv, records, actual_date)
        self.assertEqual(records, expected)
        self.assertEqual(actual_date, date)

    def test_dry_run_or_failed_or_direct_audit_cannot_pass_acceptance(self):
        bundle, _, _, _ = self.bundle()
        variants = []
        for key, value in [('dryRun', True), ('storage', 'other')]:
            changed = copy.deepcopy(bundle); changed['report'][key] = value; variants.append(changed)
        changed = copy.deepcopy(bundle)
        changed['report']['sources']['chengdu']['error'] = 'upstream failed'; variants.append(changed)
        changed = copy.deepcopy(bundle)
        changed['report']['sources']['chengdu']['channels']['official']['transport'] = 'direct'; variants.append(changed)
        for changed in variants:
            with self.assertRaisesRegex(ValueError, 'successful real'):
                published_observations(changed)

    def test_audit_rejects_missing_zero_fill_and_wrong_source(self):
        bundle, _, _, date = self.bundle()
        point = bundle['shards']['estate_chengdu_transactions:2026']['series'][
            'estate.kvcore.estate_chengdu_transactions.newhome_count']['points'][date]
        point['value'] = None
        with self.assertRaisesRegex(ValueError, 'missing'):
            published_observations(bundle)
        point['value'] = 34
        point['sourceUrl'] = 'https://other-source.example'
        with self.assertRaisesRegex(ValueError, 'provenance mismatch'):
            published_observations(bundle)


if __name__ == '__main__':
    unittest.main()

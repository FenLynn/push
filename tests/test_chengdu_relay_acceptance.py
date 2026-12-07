import copy
import os
import unittest
from unittest.mock import Mock, patch

from core.chengdu_public import PUBLIC_PAGE, RELAY_BASE, parse_chengdu
from core.estate_core_sources import EstateKVArchive
from core.macro_core_kv import MemoryKV
from scripts.verify_chengdu_relay import verify_kv, verify_relay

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
        self.assertEqual(sleep.call_count, 2)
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


if __name__ == '__main__':
    unittest.main()

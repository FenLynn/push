import datetime as dt
import json
import unittest
import tempfile
from core.macro_core_kv import MemoryKV
from core.valuation_kv import ValuationArchive, KEY, PREFIX, BUDGET_KEY, encode, decode, packed
from core.valuation_sources import parse_industries


class DeletableKV(MemoryKV):
    def delete(self, key):
        self.values.pop(key, None)
        return {'success': True}


META = {'a1': {'label': 'TEST ONLY', 'kind': 'industry', 'frequency': 'daily', 'provider': 'TEST',
    'sourceUrl': 'https://example.com', 'definition': 'TEST ONLY', 'focus': '',
    'metrics': {'pe_ttm': {'label': 'PE', 'unit': '倍'}, 'pb': {'label': 'PB', 'unit': '倍'}}}}


def rows(value=12.1234567890123, date='2026-12-04'):
    return [{'code': 'a1', 'date': date, 'values': {'pe_ttm': value, 'pb': None}}]


class ValuationTests(unittest.TestCase):
    def test_run_budget_is_checked_before_any_write_and_old_manifest_is_not_touched(self):
        kv = MemoryKV(); a = ValuationArchive(kv)
        a.upsert('test', META, rows(date='2017-01-03') + rows())
        with self.assertRaisesRegex(RuntimeError, 'write budget deferred'):
            a.publish(write_budget=3)
        self.assertEqual(kv.values, {})

    def test_daily_budget_persists_across_runs_resets_at_utc_day_and_counts_metadata(self):
        kv = MemoryKV(); a = ValuationArchive(kv, '2026-12-05T00:01:00+00:00')
        a.upsert('test', META, rows(date='2017-01-03') + rows()); result = a.publish(daily_write_budget=4)
        self.assertEqual(result['writeBudget']['reservedThisRun'], 4)
        previous = dict(kv.values)
        b = ValuationArchive(kv, '2026-12-05T12:00:00+00:00')
        with self.assertRaisesRegex(RuntimeError, 'daily remaining 0'):
            b.publish(daily_write_budget=4)
        self.assertEqual(kv.values, previous)
        c = ValuationArchive(kv, '2026-12-06T00:01:00+00:00'); c.publish(daily_write_budget=4)
        self.assertEqual(json.loads(kv.values[BUDGET_KEY])['reservedWrites'], 2)
        self.assertEqual(json.loads(kv.values[BUDGET_KEY])['date'], '2026-12-06')

    def test_temporary_retry_cache_and_partial_immutable_reuse_do_not_repeat_full_history_writes(self):
        class QuotaKV(MemoryKV):
            quota = False
            def put(self, key, value):
                if self.quota and key == KEY:
                    return {'success': False, 'error': 'quota TEST ONLY'}
                return super().put(key, value)
        kv = QuotaKV(); a = ValuationArchive(kv)
        a.upsert('test', META, rows(date='2017-01-03') + rows())
        with tempfile.TemporaryDirectory() as directory:
            a.save_staging(directory); kv.quota = True
            with self.assertRaisesRegex(RuntimeError, 'manifest publication failed'):
                a.publish()
            self.assertNotIn(KEY, kv.values)
            b = ValuationArchive(kv); self.assertTrue(b.restore_staging(directory))
            kv.quota = False; result = b.publish()
            self.assertEqual(result['partWrites'], 0)
            self.assertEqual(result['reusedParts'], 2)
            self.assertEqual(b.manifest['objects']['test:a1']['count'], 2)
            self.assertFalse(ValuationArchive(kv).restore_staging(directory), 'A stale retry must not overwrite a newer manifest')

    def test_lossless_columnar_roundtrip_and_missing_values(self):
        body = {'dates': ['2017-01-03', '2017-01-05'], 'columns': {'pe': [12.1234567890123, None], 'pb': [-1.2, 0]}}
        self.assertEqual(decode(encode(body)), body)
        self.assertEqual(encode(body), encode(body))

    def test_closed_history_and_recent_increment_are_separate_no_unchanged_part_snapshot(self):
        kv = MemoryKV(); a = ValuationArchive(kv, '2026-12-05T00:00:00+00:00')
        a.upsert('test', META, rows(date='2017-01-03') + rows()); result = a.publish()
        self.assertEqual(result['partWrites'], 2)
        b = ValuationArchive(kv, '2026-12-06T00:00:00+00:00')
        b.upsert('test', META, rows()); result = b.publish()
        self.assertEqual(result['partWrites'], 0)
        self.assertEqual(len([k for k in kv.values if k.startswith(PREFIX)]), 2)
        b = ValuationArchive(kv, '2026-12-07T00:00:00+00:00'); b.upsert('test', META, rows(13, '2026-12-07'))
        result = b.publish(); self.assertEqual(result['partWrites'], 1)
        self.assertEqual(len(b.manifest['parts']), 2)
        old = b.manifest['parts']['test:2017']; self.assertEqual(old, a.manifest['parts']['test:2017'])

    def test_revision_is_sparse_and_original_precision_retained(self):
        kv = MemoryKV(); a = ValuationArchive(kv); a.upsert('test', META, rows()); a.publish()
        b = ValuationArchive(kv); b.upsert('test', META, rows(13.9876543210123)); b.publish()
        part = b.part('test', '2026-12'); body = decode(part['objects']['a1'])
        self.assertEqual(body['columns']['pe_ttm'], [13.9876543210123])
        self.assertEqual(body['revisions'][0]['before']['pe_ttm'], 12.1234567890123)
        self.assertNotIn('sourceUrl', body)

    def test_retired_own_parts_are_deleted_only_after_grace_and_no_live_key_is_deleted(self):
        kv = DeletableKV(); a = ValuationArchive(kv, '2026-12-05T00:00:00+00:00'); a.upsert('test', META, rows()); a.publish()
        old = next(iter(a.manifest['parts'].values()))['key']
        b = ValuationArchive(kv, '2026-12-06T00:00:00+00:00'); b.upsert('test', META, rows(13)); b.publish()
        self.assertIn(old, kv.values)
        c = ValuationArchive(kv, '2026-12-15T00:00:00+00:00'); result = c.publish()
        self.assertNotIn(old, kv.values); self.assertEqual(result['deletedParts'], 1)
        self.assertTrue(all(ref['key'] in kv.values for ref in c.manifest['parts'].values()))

    def test_conflict_and_failed_staging_never_replace_manifest(self):
        kv = MemoryKV(); a = ValuationArchive(kv); b = ValuationArchive(kv)
        a.upsert('test', META, rows()); a.publish(); prior = kv.values[KEY]
        b.upsert('test', META, rows(14))
        with self.assertRaisesRegex(RuntimeError, 'Concurrent'): b.publish()
        self.assertEqual(kv.values[KEY], prior)

    def test_invalid_definition_values_and_duplicate_dates_are_rejected(self):
        a = ValuationArchive(MemoryKV())
        with self.assertRaises(ValueError): a.upsert('test', META, rows(float('nan')))
        with self.assertRaises(ValueError): a.upsert('test', META, rows() + rows(20))

    def test_year_rollover_compacts_months_once_without_losing_data_or_revisions(self):
        kv = MemoryKV(); a = ValuationArchive(kv, '2026-12-05T00:00:00+00:00')
        a.upsert('test', META, rows(date='2026-01-02') + rows()); a.publish()
        b = ValuationArchive(kv, '2026-12-06T00:00:00+00:00'); b.upsert('test', META, rows(20)); b.publish()
        c = ValuationArchive(kv, '2027-01-05T00:00:00+00:00'); c.publish()
        self.assertEqual(set(c.manifest['parts']), {'test:2026'})
        self.assertEqual(c.manifest['objects']['test:a1']['count'], 2)
        body = decode(c.part('test', '2026')['objects']['a1'])
        self.assertEqual(body['dates'], ['2026-01-02', '2026-12-04'])
        self.assertEqual(len(body['revisions']), 1)

    def test_monthly_moving_snapshot_is_not_accumulated_as_fake_daily_history(self):
        meta = json.loads(json.dumps(META)); meta['a1']['frequency'] = 'monthly'
        kv = MemoryKV(); a = ValuationArchive(kv, '2026-12-05T00:00:00+00:00')
        a.replace_monthly_snapshot('test', meta, rows(date='2026-11-30') + rows()); a.publish()
        b = ValuationArchive(kv, '2026-12-08T00:00:00+00:00')
        b.replace_monthly_snapshot('test', meta, rows(date='2026-11-30') + rows(20, '2026-12-07')); b.publish()
        body = decode(b.part('test', '2026-12')['objects']['a1'])
        self.assertEqual(body['dates'], ['2026-12-07'])
        self.assertEqual(b.manifest['objects']['test:a1']['count'], 2)

    def test_real_source_field_mapping_does_not_relabel_pork_or_military(self):
        objects, data = parse_industries([{'BOARD_CODE': '016147', 'BOARD_NAME': '养殖业', 'TRADE_DATE': '2017-01-03 00:00:00',
            'PE_TTM': 18.1234567890123, 'PE_LAR': None, 'PB_MRQ': 2, 'PS_TTM': 0}])
        self.assertEqual(objects['016147']['label'], '养殖业')
        self.assertIn('不是纯猪肉', objects['016147']['definition'])
        self.assertEqual(data[0]['values']['pe_ttm'], 18.1234567890123)
        self.assertEqual(data[0]['values']['ps_ttm'], 0)
        self.assertEqual(data[0]['values']['pe_lyr'], None)


if __name__ == '__main__': unittest.main()

import datetime as dt
import json
import unittest
import tempfile
from unittest.mock import patch
from core.macro_core_kv import MemoryKV
from core.valuation_kv import ValuationArchive, KEY, PREFIX, BUDGET_KEY, encode, decode, packed
from core.valuation_sources import parse_industries, parse_csi_history, parse_funddb_chinext, parse_funddb_history, ValuationClient
from scripts.collect_valuation import recent_and_recovered
from scripts.audit_valuation_gaps import analyse_points, industry_gap_values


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
    def test_source_no_data_is_not_zero_and_unknown_errors_are_not_silently_accepted(self):
        self.assertEqual(industry_gap_values({'code': 9201, 'result': None, 'message': '返回数据为空'}, {}), {})
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            industry_gap_values({'code': 403, 'result': None, 'message': 'denied'}, {})
    def test_readonly_audit_counts_zero_yield_and_distinguishes_explicit_from_absent_native_days(self):
        meta = {'id': 'TEST ONLY', 'frequency': 'daily', 'count': 2}
        sessions = {'2026-12-01', '2026-12-02', '2026-12-03', '2026-12-04'}
        points = [{'date': '2026-12-01', 'value': 0}, {'date': '2026-12-02', 'value': None}, {'date': '2026-12-04', 'value': 2.34567}]
        result = analyse_points(meta, points, sessions)
        self.assertEqual(result['valid'], 2)
        self.assertEqual(result['explicitNulls'], ['2026-12-02'])
        self.assertEqual(result['absentSessions'], ['2026-12-03'])
        self.assertEqual(result['recoverable'], [])
        self.assertEqual(analyse_points(meta, points, sessions | {'2026-12-07'})['trailingUnobservedSessions'], ['2026-12-07'])
        with self.assertRaisesRegex(ValueError, 'count differs'):
            analyse_points({**meta, 'count': 3}, points, sessions)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            analyse_points(meta, points + points[:1], sessions)
    def test_only_original_native_republished_values_repair_old_nulls_without_rewriting_good_history(self):
        kv = MemoryKV(); a = ValuationArchive(kv, '2026-12-05T00:00:00+00:00')
        a.upsert('test', META, rows(10, '2024-01-02') + rows(None, '2024-01-03') + rows(20))
        a.publish()
        b = ValuationArchive(kv, '2026-12-05T01:00:00+00:00')
        gaps = b.null_dates('test', 'a1', 'pe_ttm', '2026-11-20')
        self.assertEqual(gaps, {'2024-01-03'})
        self.assertEqual(b.null_dates('other_source', 'a1', 'pe_ttm', '2026-11-20'), set())
        with self.assertRaisesRegex(ValueError, 'Unknown gap metric'):
            b.null_dates('test', 'a1', 'wrong_metric', '2026-11-20')
        # A missing source day remains null; a revision to a good old value is
        # NOT accepted by the targeted repair path, nor is an untracked day.
        incoming = rows(999, '2024-01-02') + rows(None, '2024-01-03') + rows(33, '2024-01-04') + rows(20)
        chosen, recovered = recent_and_recovered(incoming, '2026-11-20', gaps, 'pe_ttm')
        self.assertEqual(recovered, 0); self.assertEqual(chosen, rows(20))
        b.upsert('test', META, chosen)
        self.assertEqual(b.publish()['partWrites'], 0)
        c = ValuationArchive(kv, '2026-12-05T02:00:00+00:00')
        chosen, recovered = recent_and_recovered(rows(11.23456789, '2024-01-03') + rows(20), '2026-11-20', gaps, 'pe_ttm')
        self.assertEqual(recovered, 1)
        c.upsert('test', META, chosen); self.assertEqual(c.publish()['partWrites'], 1)
        body = decode(c.part('test', '2024')['objects']['a1'])
        self.assertEqual(body['columns']['pe_ttm'], [10, 11.23456789])
        self.assertEqual(body['revisions'][0]['before']['pe_ttm'], None)
        self.assertEqual(c.null_dates('test', 'a1', 'pe_ttm', '2026-11-20'), set())

    def test_gap_lookup_reads_only_gap_periods_and_never_treats_zero_as_missing(self):
        class CountingKV(MemoryKV):
            def get(self, key):
                self.reads.append(key); return super().get(key)
        kv = CountingKV(); kv.reads = []
        a = ValuationArchive(kv, '2026-12-05T00:00:00+00:00')
        a.upsert('test', META, rows(0, '2023-01-03') + rows(None, '2024-01-03') + rows(20))
        a.publish(); b = ValuationArchive(kv, '2026-12-05T01:00:00+00:00'); kv.reads = []
        self.assertEqual(b.null_dates('test', 'a1', 'pe_ttm', '2026-11-20'), {'2024-01-03'})
        self.assertEqual(kv.reads, [b.manifest['parts']['test:2024']['key']])
        body = b.part('test', '2024'); body['objects'].pop('a1')
        with self.assertRaisesRegex(ValueError, 'missing object'):
            b.null_dates('test', 'a1', 'pe_ttm', '2026-11-20')

    def test_decade_sufficiency_counts_real_values_not_null_session_markers(self):
        class FakeResponse:
            def json(self):
                return {'code': '000300.SH', 'name': '沪深300', 'metric': 'pb', 'series': [
                    {'date': '2016-12-05', 'value': 1.5}, {'date': '2026-12-04', 'value': 2.5}]}
        class FakeClient(ValuationClient):
            def get(self, *args, **kwargs):
                return FakeResponse()
        sessions = {(dt.date(2016, 12, 5) + dt.timedelta(days=i)).isoformat() for i in range(3653)}
        with self.assertRaisesRegex(ValueError, 'unexpectedly short'):
            FakeClient().funddb_history('000300', 'pb', sessions)

    def test_public_pb_and_dividend_are_separate_native_columns_with_zero_yield_retained(self):
        payload = {'code': '931152.CSI', 'name': 'CS创新药', 'metric': 'xilv', 'series': [
            {'date': '2019-04-22', 'value': 0}, {'date': '2019-04-23', 'value': .8546},
            {'date': '2019-04-24', 'value': None}]}
        sessions = {'2019-04-22', '2019-04-23', '2019-04-24'}
        objects, data = parse_funddb_history(payload, '931152', 'xilv', sessions)
        self.assertEqual(objects['931152']['metrics']['dividend_yield']['unit'], '%')
        self.assertEqual(data[0]['values']['dividend_yield'], 0)
        self.assertEqual(data[1]['values']['dividend_yield'], .8546)
        self.assertIn('反向', objects['931152']['definition'])
        payload['metric'] = 'pb'
        objects, data = parse_funddb_history(payload, '931152', 'pb', sessions)
        self.assertEqual(set(objects['931152']['metrics']), {'pb'})
        self.assertIn('不标成滚动', objects['931152']['definition'])
        payload['code'] = '399808.SZ'
        with self.assertRaisesRegex(ValueError, 'identity mismatch'):
            parse_funddb_history(payload, '931152', 'pb', sessions)

    def test_missing_native_sessions_are_null_gaps_not_estimated_pb_values(self):
        payload = {'code': '000300.SH', 'name': '沪深300', 'metric': 'pb', 'series': [
            {'date': '2019-04-22', 'value': 2.12345}, {'date': '2019-04-24', 'value': 2.23456}]}
        objects, rows = parse_funddb_history(payload, '000300', 'pb', {'2019-04-22', '2019-04-23', '2019-04-24'})
        self.assertEqual([row['values']['pb'] for row in rows], [2.12345, None, 2.23456])
        a = ValuationArchive(MemoryKV()); a.upsert('funddb_pb', objects, rows)
        self.assertEqual(a.manifest['objects']['funddb_pb:000300']['bounds']['2019']['metrics']['pb'], 2)

    def test_official_history_peg_is_petttm_not_pe1_or_peg_and_never_fills_dates(self):
        payload = {'code': '200', 'data': [
            {'indexCode': '931152', 'indexNameCn': 'CS创新药', 'tradeDate': date, 'peg': value}
            for date, value in [('20190412', None), ('20190415', 36.43), ('20190416', None),
                                ('20190417', -2), ('20190418', 0), ('20190419', 37.04), ('20190420', 37.04)]]}
        sessions = {'2019-04-12', '2019-04-15', '2019-04-16', '2019-04-17', '2019-04-18', '2019-04-19'}
        objects, values = parse_csi_history(payload, '931152', '2019-04-12', '2019-04-20', sessions)
        self.assertEqual(set(objects['931152']['metrics']), {'pe_ttm'})
        self.assertIn('并非PEG', objects['931152']['definition'])
        self.assertEqual([r['date'] for r in values], sorted(sessions - {'2019-04-12'}))
        self.assertEqual([r['values']['pe_ttm'] for r in values], [36.43, None, -2, 0, 37.04])
        payload['data'][0]['indexCode'] = '399808'
        with self.assertRaisesRegex(ValueError, 'identity mismatch'):
            parse_csi_history(payload, '931152', '2019-04-12', '2019-04-20', sessions)

    def test_official_history_rejects_duplicate_or_out_of_range_and_no_valuation_is_not_price(self):
        row = {'indexCode': '399808', 'indexNameCn': '中证新能', 'tradeDate': '20180618', 'peg': 30, 'close': 1000}
        payload = {'code': 200, 'data': [row]}
        self.assertEqual(parse_csi_history(payload, '399808', '2018-06-18', '2018-06-20', {'2018-06-19'}), ({}, []))
        with self.assertRaisesRegex(ValueError, 'duplicated'):
            parse_csi_history({'code': 200, 'data': [row, row]}, '399808', '2018-06-18', '2018-06-20', {'2018-06-18'})
        row['peg'] = None
        self.assertEqual(parse_csi_history(payload, '399808', '2018-06-18', '2018-06-20', {'2018-06-18'}), ({}, []))

    def test_public_chinext_daily_pe_stays_distinct_from_market_average_and_csi(self):
        payload = {'code': '399006.SZ', 'name': '创业板指', 'metric': 'pe', 'series': [
            {'date': '2016-12-05', 'value': 45.874}, {'date': '2016-12-06', 'value': 45.9}]}
        objects, values = parse_funddb_chinext(payload, {'2016-12-05', '2016-12-06'})
        self.assertEqual(objects['399006']['symbol'], 'sz399006')
        self.assertEqual(set(objects['399006']['metrics']), {'provider_pe'})
        self.assertIn('未披露加权方法', objects['399006']['definition'])
        self.assertEqual(values[0]['values']['provider_pe'], 45.874)
        payload['code'] = '399808.SZ'
        with self.assertRaisesRegex(ValueError, 'identity mismatch'):
            parse_funddb_chinext(payload, {'2016-12-05'})

    def test_history_fetch_uses_one_bounded_request_and_rejects_twenty_day_decade(self):
        class FakeResponse:
            def json(self):
                return {'code': 200, 'data': [{'indexCode': '399808', 'indexNameCn': '中证新能',
                    'tradeDate': '20261204', 'peg': 16.79}]}
        class FakeClient(ValuationClient):
            calls = 0
            def get(self, *args, **kwargs):
                self.calls += 1; return FakeResponse()
        client = FakeClient()
        days = {(dt.date(2016, 12, 5) + dt.timedelta(days=i)).isoformat() for i in range(3653)}
        with self.assertRaisesRegex(ValueError, 'short/truncated'):
            client.csi_history('399808', '2016-12-05', '2026-12-05', days)
        self.assertEqual(client.calls, 1)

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
            # A report/cache refresh after failure must not mark prepared keys
            # as already published and then skip staging them on the next run.
            a.save_staging(directory)
            b = ValuationArchive(kv); self.assertTrue(b.restore_staging(directory))
            kv.quota = False; result = b.publish()
            self.assertEqual(result['partWrites'], 0)
            self.assertEqual(result['reusedParts'], 2)
            self.assertEqual(b.manifest['objects']['test:a1']['count'], 2)
            self.assertTrue(all(ref['key'] in kv.values for ref in b.manifest['parts'].values()))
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

    def test_late_predecessor_visibility_replays_verified_facts_without_refetch(self):
        kv = MemoryKV()
        base = ValuationArchive(kv, '2026-12-07T00:00:00+00:00')
        base.upsert('test', META, rows(date='2026-12-01')); base.publish()
        stale = ValuationArchive(kv, '2026-12-07T00:02:00+00:00')
        predecessor = ValuationArchive(kv, '2026-12-07T00:01:00+00:00')
        predecessor.upsert('test', META, rows(20, '2026-12-03')); predecessor.publish()
        observed = rows(30, '2026-12-04')
        stale.upsert('test', META, observed); stale.source_status('test')
        observed[0]['values']['pe_ttm'] = 999  # Caller mutation is not a verified fact.
        sleeps = []
        with patch('core.valuation_sources.ValuationClient', side_effect=AssertionError('No source fetch on a publication retry')):
            result = stale.publish_with_conflict_retry(sleep=sleeps.append)
        body = decode(stale.part('test', '2026-12')['objects']['a1'])
        self.assertEqual(body['dates'], ['2026-12-01', '2026-12-03', '2026-12-04'])
        self.assertEqual(body['columns']['pe_ttm'], [12.1234567890123, 20, 30])
        self.assertEqual(sleeps, [20])
        self.assertEqual(result['publicationConflictRetries'], 1)
        self.assertEqual(stale.manifest['sources']['test']['lastSuccessAt'], '2026-12-07T00:02:00+00:00')

    def test_conflict_retry_never_overwrites_a_newer_concurrent_snapshot(self):
        kv = MemoryKV(); stale = ValuationArchive(kv, '2026-12-07T00:01:00+00:00')
        stale.upsert('test', META, rows(10))
        newer = ValuationArchive(kv, '2026-12-07T00:02:00+00:00')
        newer.upsert('test', META, rows(20)); newer.publish()
        before = dict(kv.values)
        with self.assertRaisesRegex(RuntimeError, 'Newer/concurrent'):
            stale.publish_with_conflict_retry(sleep=lambda _: None)
        self.assertEqual(kv.values, before)

    def test_legacy_staging_without_verified_operations_cannot_be_rebased(self):
        kv = MemoryKV(); stale = ValuationArchive(kv, '2026-12-07T00:02:00+00:00')
        stale.upsert('test', META, rows(10)); stale.replayable = False
        predecessor = ValuationArchive(kv, '2026-12-07T00:01:00+00:00')
        predecessor.upsert('test', META, rows(20)); predecessor.publish()
        before = dict(kv.values)
        sleeps = []
        with self.assertRaisesRegex(RuntimeError, 'Legacy valuation staging'):
            stale.publish_with_conflict_retry(sleep=sleeps.append)
        self.assertEqual(kv.values, before)
        self.assertEqual(sleeps, [])

    def test_resuming_cache_does_not_relabel_old_facts_as_new_observations(self):
        kv = MemoryKV(); base = ValuationArchive(kv, '2026-12-07T00:00:00+00:00')
        base.upsert('test', META, rows(1)); base.publish()
        pending = ValuationArchive(kv, '2026-12-07T00:01:00+00:00')
        pending.upsert('test', META, rows(10))
        with tempfile.TemporaryDirectory() as folder:
            pending.save_staging(folder)
            resumed = ValuationArchive(kv, '2026-12-07T00:03:00+00:00')
            self.assertTrue(resumed.restore_staging(folder))
            self.assertEqual(resumed.replay_floor, '2026-12-07T00:01:00+00:00')
            newer = ValuationArchive(kv, '2026-12-07T00:02:00+00:00')
            newer.upsert('test', META, rows(20)); newer.publish()
            before = dict(kv.values)
            with self.assertRaisesRegex(RuntimeError, 'Newer/concurrent'):
                resumed.publish_with_conflict_retry(sleep=lambda _: None)
            self.assertEqual(kv.values, before)

    def test_publication_retry_keeps_monthly_snapshot_semantics_and_staged_facts(self):
        meta = json.loads(json.dumps(META)); meta['a1']['frequency'] = 'monthly'
        kv = MemoryKV(); base = ValuationArchive(kv, '2026-12-05T00:00:00+00:00')
        base.replace_monthly_snapshot('test', meta, rows(date='2026-11-30') + rows()); base.publish()
        stale = ValuationArchive(kv, '2026-12-08T00:00:00+00:00')
        stale.replace_monthly_snapshot('test', meta, rows(date='2026-11-30') + rows(30, '2026-12-08'))
        with tempfile.TemporaryDirectory() as folder:
            stale.save_staging(folder)
            restored = ValuationArchive(kv, now=stale.now)
            self.assertTrue(restored.restore_staging(folder))
            predecessor = ValuationArchive(kv, '2026-12-07T00:00:00+00:00')
            predecessor.replace_monthly_snapshot('test', meta, rows(date='2026-11-30') + rows(20, '2026-12-07'))
            predecessor.publish()
            restored.publish_with_conflict_retry(sleep=lambda _: None)
        body = decode(restored.part('test', '2026-12')['objects']['a1'])
        self.assertEqual(body['dates'], ['2026-12-08'])
        self.assertEqual(body['columns']['pe_ttm'], [30])
        self.assertEqual(restored.manifest['objects']['test:a1']['count'], 2)

    def test_publication_retry_does_not_retry_quota_or_a_second_conflict(self):
        a = ValuationArchive(MemoryKV())
        for error in ('Valuation write budget deferred', 'Valuation KV read failed', 'HTTP 403'):
            with patch.object(ValuationArchive, 'publish', side_effect=RuntimeError(error)) as publish:
                sleeps = []
                with self.assertRaisesRegex(RuntimeError, error):
                    a.publish_with_conflict_retry(sleep=sleeps.append)
                self.assertEqual(publish.call_count, 1)
                self.assertEqual(sleeps, [])
        with patch.object(ValuationArchive, 'publish', side_effect=RuntimeError('Concurrent valuation writer; previous manifest retained')) as publish:
            sleeps = []
            with self.assertRaisesRegex(RuntimeError, 'Concurrent'):
                a.publish_with_conflict_retry(sleep=sleeps.append)
            self.assertEqual(publish.call_count, 2)
            self.assertEqual(sleeps, [20])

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

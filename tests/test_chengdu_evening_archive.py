import copy
import datetime as dt
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import yaml
from core.chengdu_public import (CST, ChengduSourcesUnavailable, gap_target, has_citywide_day,
                                parse_chengdu, PUBLIC_PAGE)
from core.estate_core_sources import EstateKVArchive
from core.macro_core_kv import MemoryKV
from scripts.collect_estate_core import check_gap_release, main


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
        self.assertEqual(writer['id'], 'writer')
        for step in (readback, receipt):
            self.assertIn("steps.writer.outputs.chengdu_missing != 'true'", step['if'])
        finance = yaml.safe_load((root / '.github/workflows/finance.yml').read_text(encoding='utf-8'))
        self.assertTrue(finance['jobs']['estate-core-kv']['with']['skip_chengdu'])
        self.assertIn('inputs.schedule_slot', finance['jobs']['estate-core-kv']['with']['chengdu_gap_slot'])
        self.assertIn('inputs.chengdu_gap_slot', writer['env']['CHENGDU_GAP_SLOT'])

    def test_gap_targets_use_beijing_slot_not_machine_date(self):
        for slot, day in [('2026-12-14T12:00:00.000Z','2026-12-14'),
                          ('2026-12-14T23:00:00.000Z','2026-12-14'),
                          ('2026-12-15T04:30:00Z','2026-12-14'),
                          ('2026-12-14T23:00:15.000Z','2026-12-14'),
                          ('2026-12-15T04:30:15.000Z','2026-12-14'),
                          ('2026-12-15T12:00:15.000Z','2026-12-15'),
                          ('2026-12-15T07:00:59.999+08:00','2026-12-14'),
                          ('2026-01-01T07:00:00+08:00','2025-12-31')]:
            now = dt.datetime.fromisoformat(slot.replace('Z','+00:00'))
            self.assertEqual(gap_target(slot, now + dt.timedelta(minutes=5)), day)
            self.assertEqual(gap_target(slot, now + dt.timedelta(minutes=75, microseconds=-1)), day)
            self.assertIsNone(gap_target(slot, now - dt.timedelta(microseconds=1)))
            self.assertIsNone(gap_target(slot, now - dt.timedelta(minutes=1)))
            self.assertIsNone(gap_target(slot, now + dt.timedelta(minutes=75)))
        for invalid in ('2026-12-15T07:01:15+08:00','2026-12-15T12:29:59+08:00','2026-12-15T20:01:00+08:00'):
            self.assertIsNone(gap_target(invalid, dt.datetime.fromisoformat(invalid)))
        now = dt.datetime(2026,12,15,10,tzinfo=CST)
        for slot in ('', 'manual', '2026-12-15T10:00:00', '2026-12-15T02:00Z'):
            self.assertIsNone(gap_target(slot, now))

    def test_gap_checks_four_exact_daily_points_including_real_zero(self):
        kv = MemoryKV()
        archive = EstateKVArchive(kv)
        archive.ingest(release(count=0, area=0))
        archive.ingest(release(date='2024-10-04'))
        archive.publish()
        archive = EstateKVArchive(kv)
        self.assertFalse(has_citywide_day(archive, '2024-10-03'))
        self.assertTrue(has_citywide_day(archive, '2024-10-02'))
        shard = archive.shard('estate_chengdu_transactions', '2024')
        for row in shard['series'].values():
            current = row['points'].pop('2024-10-02')
            self.assertFalse(has_citywide_day(archive, '2024-10-02'))
            row['points']['2024-10-02'] = current

    def test_gap_runs_share_one_v2_write_and_skip_after_verified_recovery(self):
        from core.finance_book import Book, FORMAT, SWITCH
        from core.macro_core_kv import packed
        kv = MemoryKV()
        kv.finance_remote = True
        kv.values[SWITCH] = packed({'format': FORMAT})
        book = Book('estate')
        book.meta['core'] = dict(version=1,storage='kv',series={},documents={},sources={})
        book.publish(kv,bootstrap=True)
        client = Mock(history_errors={})
        target = '2024-10-02'
        client.chengdu_channels = {'official': {'status':'ok','transport':'vps_relay','date':target}}
        def collect(source, history):
            if source == 'chengdu':
                self.assertEqual(client.recovery_date, target)
                if not available:
                    raise ChengduSourcesUnavailable({
                        'official': dict(status='unavailable', error='denied', transport='vps_relay', reason='gateway_denied'),
                        'public_backup': dict(status='unavailable', error='empty', reason='no_observation')})
                return [release(status='daily')]
            group = {'nbs':'estate_sales','land':'estate_land','credit':'estate_credit'}[source]
            return [dict(group=group, schema='test', source='test', url='https://example.org/'+source,
                         records=[dict(metric='example',label='test',date='2024-09-30',unit='index',
                                       frequency='monthly',value=10)])]
        client.collect.side_effect = collect
        for available, expected in [(False,'missing'), (True,'verified'), (True,None)]:
            output = io.StringIO()
            kv.writes.clear()
            client.collect.reset_mock()
            with patch.dict(os.environ, {'CHENGDU_RELAY_SECRET':'test-only', 'CHENGDU_RECOVERY_DATE':'',
                                         'GITHUB_OUTPUT':'', 'GITHUB_STEP_SUMMARY':'', 'CHENGDU_NIGHTLY_SLOT':''}), \
                 patch('sys.argv', ['collect','--source','all','--skip-chengdu']), \
                 patch('core.kv_client.CloudflareKVClient',return_value=kv), \
                 patch('scripts.collect_estate_core.EstateClient',return_value=client), \
                 patch('scripts.collect_estate_core.gap_target',return_value=target), patch('sys.stdout', output):
                self.assertEqual(main(),0)
            report = json.loads(output.getvalue().splitlines()[-1])
            self.assertEqual(report.get('chengduGap',{}).get('status'),expected)
            self.assertEqual(report['degraded'],not available)
            self.assertEqual(kv.writes,[book.key] if expected else [])
            self.assertEqual(client.collect.call_count,4 if expected else 3)
            self.assertEqual(has_citywide_day(EstateKVArchive(kv),target),available)

    def test_expected_absence_only_degrades_scheduled_checks_and_cannot_issue_receipt(self):
        from core.finance_book import Book, FORMAT, SWITCH
        from core.macro_core_kv import packed
        kv = MemoryKV()
        kv.finance_remote = True
        kv.values[SWITCH] = packed({'format': FORMAT})
        book = Book('estate')
        book.meta['core'] = dict(version=1, storage='kv', series={}, documents={}, sources={})
        book.publish(kv, bootstrap=True)
        archive = EstateKVArchive(kv)
        archive.ingest(release())
        archive.publish()
        client = Mock(history_errors={})
        channels = {
            'official': dict(status='unavailable', error='denied', transport='vps_relay', reason='gateway_denied'),
            'public_backup': dict(status='unavailable', error='empty', reason='no_observation')}
        client.collect.side_effect = ChengduSourcesUnavailable(channels)
        with TemporaryDirectory() as temp:
            out, summary = Path(temp) / 'out', Path(temp) / 'summary'
            def run(slot='2024-10-03/21', recovery=''):
                output = io.StringIO()
                with patch.dict(os.environ, dict(CHENGDU_NIGHTLY_SLOT=slot, CHENGDU_RECOVERY_DATE=recovery,
                                                 GITHUB_OUTPUT=str(out), GITHUB_STEP_SUMMARY=str(summary))), \
                     patch('sys.argv', ['collect', '--source', 'chengdu']), patch('sys.stdout', output), \
                     patch('core.kv_client.CloudflareKVClient', return_value=kv), \
                     patch('scripts.collect_estate_core.EstateClient', return_value=client):
                    return main()
            self.assertEqual(run(), 0)
            self.assertIn('2024-10-03', summary.read_text(encoding='utf8'))
            self.assertTrue(has_citywide_day(EstateKVArchive(kv), '2024-10-02'))
            self.assertFalse(has_citywide_day(EstateKVArchive(kv), '2024-10-03'))
            kv.writes.clear()
            self.assertEqual(run(slot='2024-10-03/23'), 0)
            self.assertEqual(kv.writes, [])
            self.assertEqual(run(slot=''), 1)
            self.assertEqual(run(slot='', recovery='2024-10-03'), 1)
            channels['official'].pop('reason')  # HTTP, credential and protocol errors are not absence.
            self.assertEqual(run(), 1)
            client.collect.side_effect = RuntimeError('unexpected processing failure')
            self.assertEqual(run(), 1)
            self.assertEqual(out.read_text().splitlines(), ['chengdu_missing=true'] * 2)

    def test_incomplete_mixed_or_wrong_day_gap_never_replaces_official_data(self):
        kv = MemoryKV()
        archive = EstateKVArchive(kv)
        partial = release()
        partial['records'].pop()
        archive.ingest(partial)
        archive.publish()
        archive = EstateKVArchive(kv)
        day = '2024-10-02'
        backup = release()
        for record in backup['records']:
            record['quality'] = 'secondary'
        for batch in ([partial], [backup], [release(date='2024-10-01')], [release(), release()]):
            with self.assertRaises(ValueError):
                check_gap_release(archive,batch,day)
        self.assertFalse(has_citywide_day(archive,day))
        self.assertEqual(check_gap_release(archive,[release()],day),[release()])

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

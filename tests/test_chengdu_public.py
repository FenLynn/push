import copy
import datetime as dt
import io
import json
import unittest
from unittest.mock import Mock, patch

import requests
from core.chengdu_public import fetch_chengdu, parse_chengdu, parse_public_backup, collect_chengdu, BACKUP_PAGE, CST, ChengduSourcesUnavailable
from core.estate_core_sources import EstateKVArchive
from core.macro_core_kv import MemoryKV
from scripts.collect_estate_core import collection_exit_code, main

NOW = dt.datetime(2024, 10, 2, 19, 0, tzinfo=CST)


def page(stamp='2024-10-02 18:35', count='10', area='1200.50'):
    def table(title, n, a):
        return f'''<div class="item"><div class="title">{title}</div><table>
        <thead><tr><th>区域</th><th>中心城区</th><th>全市</th><th>郊区新城</th></tr></thead>
        <tbody><tr><td>套数(套)</td><td>{n}</td><td>{n}</td><td>0</td></tr>
        <tr><td>面积(㎡)</td><td>{a}</td><td>{a}</td><td>0.00</td></tr></tbody></table></div>'''
    return f'''<div class="home-header"><div class="card"><div>实时更新：{stamp}</div><div class="stats">
    {table('商品房今日实时成交', count, area)}{table('二手房今日实时成交', '20', '2000.00')}</div>
    <p>注：数据来源于成都市城乡房产管理局。</p></div></div>
    <script>first_hand:second_hand:trade_apartment_cnt:trade_apartment_area:</script>'''


class ChengduTests(unittest.TestCase):
    def test_single_date_recovery_rejects_wrong_backup_cutoff(self):
        session = Mock()
        session.get.return_value.text = page()
        with patch('core.chengdu_public.fetch_chengdu', side_effect=ValueError('no official data')):
            with self.assertRaises(ChengduSourcesUnavailable):
                collect_chengdu(session, NOW, target_date='2024-10-01')

    def test_secondary_acceptance_requires_exact_date_scope_cutoff_and_readback(self):
        from scripts.verify_chengdu_relay import published_observations, verify_kv
        kv=MemoryKV()
        archive=EstateKVArchive(kv)
        backup=parse_public_backup(page(),NOW)
        archive.ingest(backup)
        channels={'official':{'status':'unavailable','transport':'vps_relay'},
                  'public_backup':{'status':'ok','date':'2024-10-02','observedAt':backup['publishedAt']}}
        archive.source_status('estate_chengdu_transactions')
        archive.manifest['sources']['estate_chengdu_transactions']['channels']=channels
        archive.publish()
        audit={'report':{'expectedDate':'2024-10-02','storage':'kv','dryRun':False,
                        'sources':{'chengdu':{'channels':channels,'releases':1}}},
               'shards':archive.shards}
        records,day=published_observations(audit)
        self.assertTrue(all(r['quality']=='secondary' for r in records))
        verify_kv(kv,records,day)
        channels['public_backup']['observedAt']='2024-10-02T18:40:00+08:00'
        with self.assertRaises(ValueError):
            published_observations(audit)
        audit['report']['expectedDate']='2024-10-03'
        with self.assertRaises(ValueError):
            published_observations(audit)

    def test_history_request_rejects_latest_snapshot_instead_of_relabelling(self):
        rows = [{'region_type': '全市', 'dated': '2024-10-02',
                 'spf_countnum': 10, 'clf_countnum': 20, 'spf_area': 1200.5, 'clf_area': 2000}]
        session = Mock()
        session.get.return_value.status_code = session.post.return_value.status_code = 200
        session.get.return_value.json.return_value = {'data': {'timestamp': '1727880000000'}}
        session.post.return_value.json.return_value = {'success': True, 'data': {'success': True, 'data': rows}}
        with self.assertRaisesRegex(ValueError, 'requested 2024-10-01, returned 2024-10-02'):
            fetch_chengdu(session, '2024-10-01')
        self.assertEqual(rows[0]['dated'], '2024-10-02')
        self.assertEqual(fetch_chengdu(session, '2024-10-02'), rows)
        # The normal daily call still accepts yesterday's explicit official date.
        self.assertEqual(fetch_chengdu(session), rows)

    def test_history_requires_valid_date_and_preserves_residential_scope(self):
        session = Mock()
        with self.assertRaises(ValueError):
            fetch_chengdu(session, '2024-02-30')
        session.get.assert_not_called()
        row = {'region_type': '全市', 'dated': '2024-10-02',
               'spf_countnum': 10, 'clf_countnum': 20, 'spf_totalarea': 99999, 'clf_totalarea': 88888}
        with self.assertRaisesRegex(ValueError, 'missing: spf_area'):
            parse_chengdu([row], expected_date='2024-10-02')
        row.update(spf_area=1200.5, clf_area=2000)
        records, date = parse_chengdu([row], expected_date='2024-10-02')
        self.assertEqual(date, '2024-10-02')
        self.assertEqual([record['value'] for record in records], [10, 20, 1200.5, 2000])

    def test_public_table_explicit_citywide_and_cutoff(self):
        release = parse_public_backup(page(), NOW)
        self.assertEqual(release['url'], BACKUP_PAGE)
        self.assertEqual(release['publishedAt'], '2024-10-02T18:35:00+08:00')
        self.assertEqual([r['value'] for r in release['records']], [10, 20, 1200.5, 2000])
        self.assertTrue(all(r['quality'] == 'secondary' and r['observationStatus'] == 'intraday' for r in release['records']))

    def test_explicit_zero_valid_but_missing_is_never_zero(self):
        self.assertEqual(parse_public_backup(page(count='0', area='0'), NOW)['records'][0]['value'], 0)
        for value in ('', '--', 'NaN', '-1', '1.5'):
            with self.assertRaises(ValueError): parse_public_backup(page(count=value), NOW)

    def test_structure_scope_dates_and_attribution_are_strict(self):
        for html in [page(stamp='2024-09-29 23:59'), page(stamp='2024-10-03 10:00'),
                     page().replace('实时更新', '更新时间未知'), page().replace('全市', '中心城区'),
                     page().replace('trade_apartment_area:', 'total_area:'),
                     page().replace('数据来源于成都市城乡房产管理局', ''),
                     page().replace('二手房今日实时成交', '商品房今日实时成交'),
                     page().replace('<td>0.00</td>', '<td>2.00</td>')]:
            with self.assertRaises(ValueError): parse_public_backup(html, NOW)

    def test_access_denial_falls_back_without_retry_or_proxy(self):
        denied = requests.Response(); denied.status_code = 403
        session = Mock()
        response = Mock(text=page()); session.get.return_value = response
        with patch('core.chengdu_public.fetch_chengdu', side_effect=requests.HTTPError(response=denied)) as official, patch('core.chengdu_public.time.sleep') as sleep:
            releases, channels = collect_chengdu(session, NOW)
        self.assertEqual(official.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(channels['official']['status'], 'unavailable')
        self.assertEqual(channels['public_backup']['status'], 'ok')
        self.assertEqual(len(releases), 1)
        self.assertEqual(session.get.call_args.args[0], BACKUP_PAGE)

    def test_both_channels_fail_explicitly_and_cached_failure_alerts(self):
        session = Mock(); session.get.return_value = Mock(text='<html>unavailable</html>')
        with patch('core.chengdu_public.fetch_chengdu', side_effect=ValueError('bad official response')):
            with self.assertRaisesRegex(ChengduSourcesUnavailable, 'sources unavailable') as error: collect_chengdu(session, NOW)
        self.assertEqual(set(error.exception.channels), {'official', 'public_backup'})
        self.assertTrue(all(channel['status'] == 'unavailable' for channel in error.exception.channels.values()))
        report = {'sources': {'chengdu': {'error': 'both failed'}}}
        self.assertEqual(collection_exit_code(report, {'series': [{'group': 'estate_chengdu_transactions', 'latest': {'value': 1}}]}), 1)

    def test_empty_server_rendered_page_is_not_a_zero_observation(self):
        html = page(count='0', area='0').replace('实时更新：2024-10-02 18:35', '')
        html = html.replace('first_hand:second_hand:trade_apartment_cnt:trade_apartment_area:', '')
        with self.assertRaisesRegex(ValueError, 'unpopulated page'):
            parse_public_backup(html, NOW)

    def test_empty_ssr_is_retried_once_and_recovery_is_fully_validated(self):
        empty = page(count='0', area='0').replace('实时更新：2024-10-02 18:35', '')
        session = Mock()
        session.get.side_effect = [Mock(text=empty), Mock(text=page())]
        with patch('core.chengdu_public.fetch_chengdu', side_effect=ValueError('official unavailable')), \
             patch('core.chengdu_public.time.sleep') as sleep:
            releases, channels = collect_chengdu(session, NOW)
        self.assertEqual(session.get.call_count, 2)
        sleep.assert_called_once_with(5)
        self.assertEqual(channels['public_backup']['status'], 'ok')
        self.assertEqual(len(releases), 1)
        self.assertEqual([r['value'] for r in releases[0]['records']], [10, 20, 1200.5, 2000])
        self.assertEqual(releases[0]['publishedAt'], '2024-10-02T18:35:00+08:00')

    def test_persistent_empty_ssr_stops_without_zero_fill_or_false_success(self):
        session = Mock()
        session.get.return_value = Mock(text=page(count='0', area='0').replace('实时更新：2024-10-02 18:35', ''))
        with patch('core.chengdu_public.fetch_chengdu', side_effect=ValueError('official unavailable')), \
             patch('core.chengdu_public.time.sleep') as sleep:
            with self.assertRaises(ChengduSourcesUnavailable) as error:
                collect_chengdu(session, NOW)
        self.assertEqual(session.get.call_count, 2)
        sleep.assert_called_once_with(5)
        self.assertEqual(error.exception.channels['public_backup']['status'], 'unavailable')
        self.assertIn('placeholder zeros', error.exception.channels['public_backup']['error'])

    def test_stale_or_changed_scope_is_not_retried_as_an_empty_shell(self):
        for html in [page(stamp='2024-09-29 23:59'), page().replace('全市', '其他区域'),
                     page().replace('trade_apartment_area:', 'total_area:'),
                     page().replace('实时更新：', '实时更新：2024-10-02 18:30 实时更新：')]:
            with self.subTest(html=html[:80]):
                session = Mock(); session.get.return_value = Mock(text=html)
                with patch('core.chengdu_public.fetch_chengdu', side_effect=ValueError('official unavailable')), \
                     patch('core.chengdu_public.time.sleep') as sleep:
                    with self.assertRaises(ChengduSourcesUnavailable):
                        collect_chengdu(session, NOW)
                self.assertEqual(session.get.call_count, 1)
                sleep.assert_not_called()

    def test_backup_access_denial_is_never_retried(self):
        denied = requests.Response(); denied.status_code = 403
        response = Mock(); response.raise_for_status.side_effect = requests.HTTPError(response=denied)
        session = Mock(); session.get.return_value = response
        with patch('core.chengdu_public.fetch_chengdu', side_effect=ValueError('official unavailable')), \
             patch('core.chengdu_public.time.sleep') as sleep:
            with self.assertRaises(ChengduSourcesUnavailable):
                collect_chengdu(session, NOW)
        self.assertEqual(session.get.call_count, 1)
        sleep.assert_not_called()

    def test_failed_channels_are_published_as_failed_not_previous_success(self):
        channels = {name: {'status': 'unavailable', 'error': 'TEST source unavailable'}
                    for name in ('official', 'public_backup')}
        out = io.StringIO()
        with patch('sys.argv', ['collect_estate_core', '--dry-run', '--source', 'chengdu']), \
             patch('scripts.collect_estate_core.EstateClient.collect', side_effect=ChengduSourcesUnavailable(channels)), \
             patch('sys.stdout', out):
            self.assertEqual(main(), 1)
        report = json.loads(out.getvalue().splitlines()[-1])
        self.assertEqual(report['sources']['chengdu']['channels'], channels)
        self.assertEqual(report['sources']['chengdu']['status'], 'retained')
        self.assertEqual(report['changed'], 0)

    def test_official_priority_newer_cutoff_and_revision_provenance(self):
        kv = MemoryKV(); archive = EstateKVArchive(kv)
        backup = parse_public_backup(page(), NOW)
        archive.ingest(backup); archive.publish()
        self.assertTrue(all(row['quality'] == 'secondary' for row in archive.manifest['series']))
        late = parse_public_backup(page(stamp='2024-10-02 18:50', count='12'), NOW)
        archive = EstateKVArchive(kv); archive.ingest(late); archive.publish()
        archive = EstateKVArchive(kv); archive.ingest(backup); archive.publish()
        sid = 'estate.kvcore.estate_chengdu_transactions.newhome_count'
        point = next(s for s in archive.manifest['series'] if s['id'] == sid)['latest']
        self.assertEqual(point['value'], 12)
        self.assertEqual(point['observedAt'], '2024-10-02T18:50:00+08:00')
        self.assertEqual(point['revisions'][0]['value'], 10)
        official = copy.deepcopy(backup)
        official.update(url='https://blmp.cdzjryb.com/fplc_daas_portal/#/todayDeal', publishedAt=None, publishedDate=None, schema='official')
        for record in official['records']:
            record.update(quality='official', observationStatus='daily')
            record.pop('observedAt', None)
        official['records'][0]['value'] = 14
        archive = EstateKVArchive(kv); archive.ingest(official); archive.publish()
        archive = EstateKVArchive(kv); archive.ingest(late); archive.publish()
        point = next(s for s in archive.manifest['series'] if s['id'] == sid)['latest']
        self.assertEqual(point['value'], 14)
        self.assertEqual(point['quality'], 'official')
        self.assertEqual(point['observationStatus'], 'daily')
        self.assertNotIn('observedAt', point)
        self.assertTrue(all(key.startswith(('estate:core:v1:', 'dashboard:estate-core:v1')) for key in kv.writes))


if __name__ == '__main__':
    unittest.main()

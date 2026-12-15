import base64
import datetime as dt
import hashlib
import hmac
import os
import unittest
from unittest.mock import Mock, patch

import requests
from core.chengdu_public import (BASE, RESOURCE, RELAY_BASE, CST, chengdu_relay_config,
                                 fetch_chengdu, collect_chengdu, ChengduSourcesUnavailable)
from scripts.collect_estate_core import missing_reason


def session_for(rows=None):
    session = Mock()
    for response in (session.get.return_value, session.post.return_value):
        response.status_code = 200
        response.headers = {'X-Chengdu-Relay': 'vps-caddy'}
    session.get.return_value.json.return_value = {'data': {'timestamp': '1796620328939'}}
    session.post.return_value.json.return_value = {'success': True, 'data': {'success': True, 'data': rows or []}}
    return session


class ChengduRelayTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'CHENGDU_RELAY_BASE_URL': RELAY_BASE,
                                          'CHENGDU_RELAY_SECRET': 'private-test-only'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_same_source_signature_body_and_date_via_two_fixed_routes(self):
        rows = [{'region_type': '全市', 'dated': '2026-12-06', 'spf_countnum': 34,
                 'clf_countnum': 0, 'spf_area': 4023.41, 'clf_area': 0}]
        session = session_for(rows)
        with patch('core.chengdu_public.secrets.token_hex', return_value='abcd1234'):
            self.assertEqual(fetch_chengdu(session, '2026-12-06'), rows)
        get_args, get_kw = session.get.call_args
        post_args, post_kw = session.post.call_args
        self.assertEqual(get_args[0], RELAY_BASE + '/chengdu/time')
        self.assertEqual(post_args[0], RELAY_BASE + '/chengdu/transactions')
        self.assertEqual(post_kw['json'], {'resource': RESOURCE, 'data': {'data': {'queryDate': '2026-12-06'}}})
        signature = base64.b64encode(hmac.new(b'fuadoifhasucvvapdanf',
            f'{RESOURCE}:1796620328939:abcd1234'.encode(), hashlib.md5).digest()).decode()
        self.assertEqual(post_kw['headers']['X-Sign'], signature)
        for kw in (get_kw, post_kw):
            self.assertEqual(kw['headers']['X-Crawler-Secret'], 'private-test-only')
            self.assertEqual(kw['headers']['User-Agent'], 'Mozilla/5.0')
            self.assertFalse(kw['allow_redirects'])
            self.assertNotIn('verify', kw)  # requests' verified TLS default is kept.

    def test_missing_secret_fails_closed_without_network(self):
        with patch.dict(os.environ, {'CHENGDU_RELAY_SECRET': ''}):
            session = session_for()
            with self.assertRaisesRegex(ValueError, 'not configured'):
                fetch_chengdu(session)
            session.get.assert_not_called()

    def test_only_fixed_verified_https_endpoint_is_accepted(self):
        for base in ['http://derp.660415.xyz:63542', 'https://example.com:63542',
                     RELAY_BASE + '/other', RELAY_BASE + '?secret=bad',
                     'https://user:pass@derp.660415.xyz:63542', 'https://derp.660415.xyz:443']:
            with self.subTest(base=base), patch.dict(os.environ, {'CHENGDU_RELAY_BASE_URL': base}):
                with self.assertRaises(ValueError):
                    chengdu_relay_config()

    def test_relay_redirect_is_not_followed(self):
        session = session_for()
        session.get.return_value.status_code = 302
        with self.assertRaisesRegex(ValueError, 'redirect refused'):
            fetch_chengdu(session)
        session.post.assert_not_called()

    def test_missing_relay_marker_is_not_official_success(self):
        session = session_for()
        session.get.return_value.headers = {}
        with self.assertRaisesRegex(ValueError, 'marker missing'):
            fetch_chengdu(session)

    def test_denied_relay_never_falls_back_to_direct_or_leaks_key_in_error(self):
        denied = requests.Response(); denied.status_code = 403
        session = session_for()
        def read(url, **kwargs):
            if url.startswith(RELAY_BASE):
                response = Mock(); response.raise_for_status.side_effect = requests.HTTPError('HTTP 403', response=denied)
                return response
            raise ValueError('public backup unavailable')
        session.get.side_effect = read
        with patch('core.chengdu_public.time.sleep') as sleep:
            with self.assertRaises(ChengduSourcesUnavailable) as error:
                collect_chengdu(session, dt.datetime(2026, 12, 7, 13, tzinfo=CST))
        sleep.assert_not_called()
        urls = [call.args[0] for call in session.get.call_args_list]
        self.assertEqual(sum(url.startswith(RELAY_BASE) for url in urls), 1)
        self.assertFalse(any(url.startswith(BASE) for url in urls))
        self.assertNotIn('private-test-only', str(error.exception))
        self.assertEqual(error.exception.channels['official']['transport'], 'vps_relay')

    def test_direct_mode_does_not_send_the_crawler_key(self):
        with patch.dict(os.environ, {'CHENGDU_RELAY_BASE_URL': '', 'CHENGDU_RELAY_SECRET': ''}):
            session = session_for()
            fetch_chengdu(session)
        self.assertEqual(session.get.call_args.args[0], BASE + '/fplc/Ticket/getTime')
        for call in (session.get.call_args, session.post.call_args):
            self.assertNotIn('X-Crawler-Secret', call.kwargs['headers'])

    def test_transient_business_failure_restarts_timestamp_and_validation(self):
        session = session_for([{'region_type':'全市', 'dated':'2026-12-14', 'spf_countnum':1,
                                'clf_countnum':0, 'spf_area':100, 'clf_area':0}])
        get_json = session.post.return_value.json
        get_json.side_effect = [{'success':True,'data':{'success':False,'status':503}}, get_json.return_value]
        with patch('core.chengdu_public.time.sleep') as sleep:
            releases, channels = collect_chengdu(session, dt.datetime(2026,12,15,tzinfo=CST), '2026-12-14')
        sleep.assert_called_once_with(5)
        self.assertEqual(session.get.call_count,2)
        self.assertEqual(channels['official']['date'],'2026-12-14')
        self.assertEqual(releases[0]['records'][0]['observationStatus'],'daily')

    def test_gateway_denial_does_not_retry_or_accept_undated_placeholders(self):
        session = session_for()
        session.post.return_value.json.return_value = {'success': False, 'status':400, 'message':'客户端未授权'}
        session.get.return_value.text = '<html/>'
        with patch('core.chengdu_public.time.sleep') as sleep, self.assertRaises(ChengduSourcesUnavailable) as err:
            collect_chengdu(session, dt.datetime(2026,12,15,tzinfo=CST), '2026-12-14')
        self.assertIn('denied client authorization',err.exception.channels['official']['error'])
        self.assertEqual(err.exception.channels['official']['reason'], 'gateway_denied')
        self.assertIsNone(missing_reason(err.exception.channels, '2026-12-14'))  # Broken HTML, not a known empty page.
        self.assertEqual(session.post.call_count,1)
        sleep.assert_not_called()

    def test_distinguish_unpublished_data_from_a_broken_relay_or_schema(self):
        day = '2026-12-14'
        now = dt.datetime(2026, 12, 15, tzinfo=CST)
        for failure, reason in [('denied', 'gateway_denied'), ('empty', 'no_observation'),
                                ('bad-marker', None), ('bad-list', None), ('bad-scope', None)]:
            session = session_for()
            session.get.return_value.text = '<div class="home-header"><div class="card">数据来源于成都市城乡房产管理局</div></div>'
            response = session.post.return_value
            if failure == 'denied':
                response.json.return_value['data'] = {'success': False, 'status': 400, 'message': '客户端未授权'}
            elif failure == 'bad-marker':
                response.headers.clear()
            elif failure == 'bad-list':
                response.json.return_value['data']['data'] = None
            elif failure == 'bad-scope':
                response.json.return_value['data']['data'] = [{'region_type': '中心城区'}]
            with self.subTest(failure=failure), patch('core.chengdu_public.time.sleep'), \
                 self.assertRaises(ChengduSourcesUnavailable) as err:
                collect_chengdu(session, now, day)
            self.assertEqual(missing_reason(err.exception.channels, day), reason)
        channels = {'official': dict(status='ok', transport='vps_relay', date='2026-12-13'),
                    'public_backup': dict(status='unavailable', reason='no_observation')}
        self.assertEqual(missing_reason(channels, day), 'older_publication')
        channels['public_backup'] = dict(status='ok', date=day)
        self.assertIsNone(missing_reason(channels, day))


if __name__ == '__main__':
    unittest.main()

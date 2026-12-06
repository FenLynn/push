import json
import unittest
from types import SimpleNamespace
from requests import Response
from core.kv_client import CloudflareKVClient


class KvTextTests(unittest.TestCase):
    def test_values_endpoint_without_charset_round_trips_our_utf8_writes(self):
        raw = '{"name":"我的有罪之人 가족관계증명서","value":1.2300}'
        response = Response()
        response.status_code = 200
        response._content = raw.encode('utf-8')
        response.encoding = 'ISO-8859-1'
        client = CloudflareKVClient(account_id='fixture', namespace_id='fixture', api_token='fixture')
        client.transport = SimpleNamespace(get=lambda *_, **__: response)
        result = client.get('dashboard:snapshot:life:latest')
        self.assertEqual(result['value'], raw)
        self.assertEqual(json.loads(result['value'])['name'], '我的有罪之人 가족관계증명서')


if __name__ == '__main__':
    unittest.main()

import logging
import json
import os
from urllib.parse import quote

import requests


class CloudflareKVClient:
    """Lightweight Cloudflare Workers KV REST client."""
    finance_remote = True

    @staticmethod
    def check_writable(key):
        if key.startswith(('macro:core:v1:', 'estate:core:v1:', 'estate:chengdu-land:v1:',
                           'valuation:history:v1:', 'valuation:write-budget:v1',
                           'dashboard:macro-core:v1','dashboard:estate-core:v1',
                           'dashboard:valuation:v1','dashboard:funding:v1')):
            raise ValueError('Frozen financial history is read-only')

    API_BASE = "https://api.cloudflare.com/client/v4"

    def __init__(self, account_id=None, namespace_id=None, api_token=None, timeout_seconds=20, direct=False):
        self.logger = logging.getLogger('Push.Core.KV')
        self.account_id = account_id or os.getenv('CLOUDFLARE_KV_ACCOUNT_ID')
        self.namespace_id = namespace_id or os.getenv('CLOUDFLARE_KV_NAMESPACE_ID')
        self.api_token = api_token or os.getenv('CLOUDFLARE_KV_API_TOKEN')
        self.timeout_seconds = max(10, min(120, int(timeout_seconds)))
        self.transport = requests.Session() if direct else requests
        if direct:
            self.transport.trust_env = False
        self.enabled = all([self.account_id, self.namespace_id, self.api_token])

        if not self.enabled:
            self.logger.warning('Cloudflare KV credentials incomplete. Snapshot export will be skipped.')

    def put(self, key, value):
        self.check_writable(key)
        if not self.enabled:
            return {'success': False, 'error': 'KV client disabled (missing credentials)'}

        encoded_key = quote(str(key), safe='')
        url = f"{self.API_BASE}/accounts/{self.account_id}/storage/kv/namespaces/{self.namespace_id}/values/{encoded_key}"
        headers = {
            'Authorization': f'Bearer {self.api_token}',
            'Content-Type': 'application/json; charset=utf-8'
        }

        try:
            response = self.transport.put(
                url,
                headers=headers,
                data=str(value).encode('utf-8'),
                timeout=self.timeout_seconds,
                proxies={'http': None, 'https': None}
            )
            payload = response.json()
            if response.status_code == 200 and payload.get('success'):
                return {'success': True}

            error_message = str(payload.get('errors', [f'HTTP {response.status_code}']))
            self.logger.error(f'KV write failed: {error_message}')
            return {'success': False, 'error': error_message}
        except Exception as exc:
            self.logger.error(f'KV request error: {exc}')
            return {'success': False, 'error': str(exc)}

    def get(self, key):
        if not self.enabled:
            return {'success': False, 'error': 'KV client disabled (missing credentials)'}

        encoded_key = quote(str(key), safe='')
        url = f"{self.API_BASE}/accounts/{self.account_id}/storage/kv/namespaces/{self.namespace_id}/values/{encoded_key}"
        headers = {'Authorization': f'Bearer {self.api_token}'}

        try:
            response = self.transport.get(
                url,
                headers=headers,
                timeout=self.timeout_seconds,
                proxies={'http': None, 'https': None}
            )
            if response.status_code == 200:
                # put() always writes UTF-8; the values endpoint may omit charset.
                response.encoding = 'utf-8'
                return {'success': True, 'value': response.text}
            if response.status_code == 404:
                return {'success': False, 'error': 'not found'}

            self.logger.error('KV read failed: HTTP %s', response.status_code)
            return {'success': False, 'error': f'HTTP {response.status_code}'}
        except Exception as exc:
            self.logger.error(f'KV request error: {exc}')
            return {'success': False, 'error': str(exc)}

    def get_many(self, keys):
        """Read immutable staging as exact text, including JSON float spelling."""
        if not self.enabled or not keys or len(keys) > 25:
            return {'success': False, 'error': 'KV staging read outside local bounds'}
        url = f'{self.API_BASE}/accounts/{self.account_id}/storage/kv/namespaces/{self.namespace_id}/bulk/get'
        try:
            response = self.transport.post(url, headers={'Authorization': f'Bearer {self.api_token}',
                'Content-Type': 'application/json'}, json={'keys': keys, 'type': 'text'},
                timeout=self.timeout_seconds, proxies={'http': None, 'https': None})
            body = response.json()
            values = (body.get('result') or {}).get('values')
            if response.status_code == 200 and body.get('success') and isinstance(values, dict):
                return {'success': True, 'values': values}
            return {'success': False, 'error': f'KV staging read failed (HTTP {response.status_code})'}
        except (requests.RequestException, ValueError):
            return {'success': False, 'error': 'KV staging read transport/response failure'}

    def put_many(self, items):
        """Bounded immutable staging, not a transaction or cheaper write quota.

        Callers publish their manifest separately only after every item succeeds.
        Never attach TTLs to historical observations.
        """
        if not self.enabled:
            return {'success': False, 'error': 'KV client disabled'}
        for key, _ in items:
            self.check_writable(key)
        body = json.dumps([{'key': key, 'value': value} for key, value in items], ensure_ascii=False).encode('utf-8')
        if not items or len(items) > 100 or len(body) > 20 * 1024 * 1024:
            return {'success': False, 'error': 'KV staging batch outside local bounds'}
        url = f'{self.API_BASE}/accounts/{self.account_id}/storage/kv/namespaces/{self.namespace_id}/bulk'
        try:
            response = self.transport.put(url, headers={'Authorization': f'Bearer {self.api_token}',
                'Content-Type': 'application/json'}, data=body, timeout=self.timeout_seconds,
                proxies={'http': None, 'https': None})
            payload = response.json()
            result = payload.get('result') or {}
            if response.status_code == 200 and payload.get('success') and not result.get('unsuccessful_keys') and result.get('successful_key_count') == len(items):
                return {'success': True}
            errors = payload.get('errors') or []
            detail = str(errors[0].get('message', ''))[:240] if errors and isinstance(errors[0], dict) else ''
            return {'success': False, 'error': f'KV bulk staging incomplete (HTTP {response.status_code}): {detail}'}
        except requests.RequestException:
            return {'success': False, 'error': 'KV bulk staging transport failure'}
        except ValueError:
            return {'success': False, 'error': 'KV bulk staging invalid response'}

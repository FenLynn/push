"""Read the TV-managed subscription prefix from existing KV configuration."""
from __future__ import annotations

import json
import os
import re
import time

from core.kv_client import CloudflareKVClient

PREFIX = 'tv:bilibili:subscription:v1:'
MARKER = 'tv:bilibili:registry:v1'
UID = re.compile(r'[1-9]\d{0,19}\Z')


def load_kv_environment(text):
    # The prepare job needs KV only, not the other credentials in PUSH_ENV_FILE.
    names = {'CLOUDFLARE_KV_ACCOUNT_ID', 'CLOUDFLARE_KV_NAMESPACE_ID', 'CLOUDFLARE_KV_API_TOKEN'}
    for raw in str(text or '').splitlines():
        line = raw.strip().removeprefix('export ')
        if not line or line.startswith('#') or '=' not in line:
            continue
        name, value = line.split('=', 1)
        name, value = name.strip(), value.strip()
        if name not in names or os.environ.get(name):
            continue
        if value.startswith(('"', "'")):
            closing = value.rfind(value[0])
            if closing < 1:
                continue
            value = value[1:closing]
        else:
            value = re.split(r'\s+#', value, maxsplit=1)[0].rstrip()
        os.environ[name] = value


def read_registry(client=None, *, now=None):
    client = client or CloudflareKVClient(direct=True)
    if not client.enabled:
        raise RuntimeError('KV subscription configuration unavailable')
    marker = client.get(MARKER)
    try:
        initialized = json.loads(marker.get('value') or '')
    except (ValueError, TypeError):
        initialized = None
    if not marker.get('success') or initialized != {'schemaVersion': 1, 'initialized': True}:
        raise RuntimeError('KV subscription registry not initialized')
    timestamp = int((time.time() if now is None else now) * 1000)
    records, cursors = {}, set()
    cursor = None
    while True:
        try:
            params = {'prefix': PREFIX, 'limit': 1000}
            if cursor:
                params['cursor'] = cursor
            response = client.transport.get(
                f'{client.API_BASE}/accounts/{client.account_id}/storage/kv/namespaces/{client.namespace_id}/keys',
                headers={'Authorization': 'Bearer ' + client.api_token}, params=params,
                timeout=client.timeout_seconds, proxies={'http': None, 'https': None})
            body = response.json()
            if response.status_code != 200 or not body.get('success') or not isinstance(body.get('result'), list):
                raise ValueError()
            for key in body['result']:
                name, record = key.get('name'), key.get('metadata')
                uid = name[len(PREFIX):] if isinstance(name, str) and name.startswith(PREFIX) else ''
                if (not UID.fullmatch(uid) or not isinstance(record, dict)
                        or record.get('schemaVersion') != 1 or record.get('uid') != uid
                        or type(record.get('active')) is not bool or type(record.get('updatedAt')) is not int
                        or not 0 < record['updatedAt'] <= timestamp + 300000
                        or not isinstance(record.get('revision'), str) or not 1 <= len(record['revision']) <= 100):
                    raise ValueError()
                records[uid] = record
            if len(records) > 1000:
                raise ValueError()
            cursor = (body.get('result_info') or {}).get('cursor')
            if not cursor:
                break
            if not isinstance(cursor, str) or cursor in cursors:
                raise ValueError()
            cursors.add(cursor)
        except Exception:
            # Do not leak credentials or turn a failed read into an empty list.
            raise RuntimeError('KV subscription read failed; existing data retained') from None
    uids = sorted(uid for uid, record in records.items() if record['active'])
    if len(uids) > 50:
        raise RuntimeError('KV subscription limit exceeded')
    return {'schemaVersion': 1, 'uids': uids}

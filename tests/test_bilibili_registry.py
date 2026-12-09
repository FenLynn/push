import json
import os
from unittest.mock import patch

import pytest

from core.bilibili_registry import MARKER, PREFIX, load_kv_environment, read_registry

NOW = 1796812602


def entry(uid, active=True):
    return dict(name=PREFIX + uid, metadata=dict(schemaVersion=1, uid=uid, active=active,
                                               updatedAt=NOW * 1000, revision='test-revision'))


class Response:
    status_code = 200

    def __init__(self, keys, cursor=''):
        self.body = {'success': True, 'result': keys, 'result_info': {'cursor': cursor}}

    def json(self):
        return self.body


class Client:
    enabled = True
    account_id, namespace_id, api_token = 'test-account', 'test-namespace', 'private-test-token'
    API_BASE = 'https://api.cloudflare.com/client/v4'
    timeout_seconds = 20

    def __init__(self, pages):
        self.pages, self.calls, self.transport = iter(pages), [], self

    def get(self, key, **kwargs):
        if key == MARKER:
            return {'success': True, 'value': json.dumps({'schemaVersion': 1, 'initialized': True})}
        assert kwargs['params']['prefix'] == PREFIX
        self.calls.append(kwargs)
        return next(self.pages)


def test_paginated_cloud_list_preserves_empty_and_disabled_registry():
    client = Client([Response([entry('450057491')], 'next'), Response([entry('946974', False), entry('2')])])
    assert read_registry(client, now=NOW)['uids'] == ['2', '450057491']
    assert len(client.calls) == 2 and client.calls[1]['params']['cursor'] == 'next'
    assert read_registry(Client([Response([])]), now=NOW)['uids'] == []
    assert read_registry(Client([Response([entry('2', False)])]), now=NOW)['uids'] == []


def test_missing_marker_never_falls_back_to_the_old_repository_list():
    client = Client([])
    client.get = lambda *_: {'success': False}
    with pytest.raises(RuntimeError, match='not initialized'):
        read_registry(client)


def test_corrupt_or_failed_reads_stop_instead_of_dropping_subscriptions():
    bad = entry('2')
    bad['metadata']['uid'] = '3'
    for client in [Client([Response([bad])]), Client([Response([], 'same'), Response([], 'same')]),
                   Client([Response([entry(str(i + 1)) for i in range(51)])])]:
        with pytest.raises(RuntimeError):
            read_registry(client, now=NOW)


def test_only_kv_configuration_is_loaded_without_overwriting_existing_values():
    with patch.dict(os.environ, {'CLOUDFLARE_KV_ACCOUNT_ID': 'keep-existing'}, clear=True):
        load_kv_environment('CLOUDFLARE_KV_ACCOUNT_ID=replace\nCLOUDFLARE_KV_API_TOKEN="test-only"\nCLOUDFLARE_KV_NAMESPACE_ID=example # note\nPUSHPLUS_TOKEN=never-load')
        assert os.environ['CLOUDFLARE_KV_ACCOUNT_ID'] == 'keep-existing'
        assert os.environ['CLOUDFLARE_KV_API_TOKEN'] == 'test-only'
        assert os.environ['CLOUDFLARE_KV_NAMESPACE_ID'] == 'example'
        assert 'PUSHPLUS_TOKEN' not in os.environ

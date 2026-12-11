import copy
from datetime import datetime, timedelta
import json
import sqlite3
from pathlib import Path

import pytest

from core.notification_delivery import BJT, EventLedger
from scripts.notify_dramas import DramaStore, PREFIX, collect, track, source_url

NOW = datetime(2026, 12, 11, 10, 0, tzinfo=BJT)
SHOW = dict(schemaVersion=1, id='signal-2', trackingEpoch='test-epoch', name='信号2', season=2, year=2026,
            active=True, following=True, sources=[dict(name='在线播放', url='https://www.iyfn.cc/vod/2026612560'),
                                                  dict(name='夸克网盘', url='https://pan.quark.cn/s/example')])


class KV:
    enabled = True

    def __init__(self):
        self.data = {PREFIX + 'show:signal-2': copy.deepcopy(SHOW)}
        self.fail_key = None

    def get(self, key):
        if key not in self.data:
            return dict(success=False, error='not found')
        return dict(success=True, value=json.dumps(self.data[key]))

    def put(self, key, value):
        if key == self.fail_key:
            return dict(success=False)
        self.data[key] = json.loads(value)
        return dict(success=True)


class Database:
    enabled = True

    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row

    def query(self, sql, params=None):
        rows = [dict(row) for row in self.db.execute(sql, params or []).fetchall()]
        self.db.commit()
        return dict(success=True, data=[dict(results=rows)])


class Channel:
    token, topic = 'test-token', 'me'

    def __init__(self, outcomes=()):
        self.outcomes, self.messages = iter(outcomes), []

    def send(self, message):
        self.messages.append(message)
        outcome = next(self.outcomes)
        message.metadata['pushplus_outcome'] = outcome
        return outcome == 'accepted'


@pytest.fixture
def setup():
    store = DramaStore(KV())
    ledger = EventLedger(Database())
    return store, ledger


def run(setup, episodes, channel=None, at=NOW, **kwargs):
    store, ledger = setup
    return track([copy.deepcopy(SHOW)], store, lambda *_: episodes, channel or Channel(),
                 ledger=ledger, clock=lambda: at, sleep=lambda _: None, **kwargs)


def test_baseline_rerun_and_old_gap_backfill_never_notify(setup):
    assert run(setup, [1, 3]) == dict(shows=1, baselines=1, newObserved=0, delivered=0, failures=0, skipped=0)
    assert run(setup, [1, 2, 3])['delivered'] == 0
    assert run(setup, [3, 2, 1, 2])['delivered'] == 0
    assert setup[0].state(SHOW)['floor'] == 3


def test_new_episode_once_across_sources_title_edits_and_feed_regression(setup):
    run(setup, [1, 2, 3])
    channel = Channel(['accepted'])
    assert run(setup, [1, 2, 3, 4, 4], channel)['delivered'] == 1
    assert '第 4 集' in channel.messages[0].content
    assert 'pan.quark.cn' in channel.messages[0].content
    setup[0].kv.data[PREFIX + 'show:signal-2']['name'] = '更名'
    assert run(setup, [3, 4])['delivered'] == 0
    assert run(setup, [1, 2])['delivered'] == 0


def test_page_success_is_recorded_before_failed_page_retries(setup):
    run(setup, [1])
    channel = Channel(['accepted'] + ['failed'] * 5)
    result = run(setup, list(range(1, 8)), channel)
    assert result['delivered'] == 5 and result['failures'] == 1
    assert list(setup[0].state(SHOW)['pending']) == ['7']
    retry = Channel(['accepted'])
    assert run(setup, list(range(1, 8)), retry)['delivered'] == 1
    assert len(retry.messages) == 1 and '第 7 集' in retry.messages[0].content
    assert run(setup, list(range(1, 8)))['delivered'] == 0


def test_failed_or_uncertain_ack_does_not_resend_accepted_message(setup):
    run(setup, [1])
    store, _ = setup
    channel = Channel(['accepted'])
    original = store.save
    calls = 0

    def fail_ack(show, state):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError('Lost KV acknowledgement')
        return original(show, state)
    store.save = fail_ack
    assert run(setup, [1, 2], channel)['failures'] == 1
    store.save = original
    assert run(setup, [1, 2])['failures'] == 0  # empty Channel would fail if called
    assert len(channel.messages) == 1 and not store.state(SHOW)['pending']


def test_failed_send_expires_at_beijing_day_boundary(setup):
    run(setup, [1])
    assert run(setup, [1, 2], Channel(['failed'] * 5))['failures'] == 1
    assert run(setup, [1, 2], at=NOW + timedelta(days=1))['delivered'] == 0
    assert not setup[0].state(SHOW)['pending']


def test_baseline_only_cannot_construct_or_send_channel(setup):
    store, ledger = setup
    def forbidden():
        raise AssertionError('Notification channel must not be touched')
    for episodes in ([1, 2, 3], [1, 2, 3], [1, 2, 3, 4]):
        assert track([SHOW], store, lambda *_: episodes, forbidden, baseline_only=True,
                     ledger=ledger, clock=lambda: NOW)['delivered'] == 0


def test_paused_removed_and_epoch_changed_are_suppressed(setup):
    run(setup, [1])
    store, ledger = setup
    for changes in ({'following': False}, {'active': False}, {'trackingEpoch': 'different-epoch'}):
        store.kv.data[PREFIX + 'show:signal-2'] = {**SHOW, **changes}
        assert run(setup, [1, 2])['skipped'] == 1
    fresh = {**SHOW, 'trackingEpoch': 'different-epoch'}
    assert track([fresh], store, lambda *_: [1, 2, 3], Channel(), ledger=ledger, clock=lambda: NOW)['baselines'] == 1


def test_baseline_write_failure_never_authorizes_notification(setup):
    store, _ = setup
    store.kv.fail_key = store.state_key(SHOW)
    assert run(setup, [1, 2, 3])['failures'] == 1
    store.kv.fail_key = None
    assert run(setup, [1, 2, 3])['baselines'] == 1


def test_cloud_collect_merges_and_retains_catalog_without_fetching_netdisks(setup):
    store, _ = setup
    class Response:
        status_code = 200
        def json(self):
            return dict(schemaVersion=1, url=SHOW['sources'][0]['url'], episodes=[1, 2, 3], checkedAt=int(NOW.timestamp() * 1000))
    class Session:
        calls = []
        def get(self, url, **kwargs):
            self.calls.append((url, kwargs['params']['url']))
            return Response()
    session = Session()
    assert collect({**SHOW, 'sources': [SHOW['sources'][1]] * 3 + [SHOW['sources'][0]]}, store, NOW, session) == [1, 2, 3]
    assert len(session.calls) == 1 and session.calls[0][0].endswith('/api/drama-source')
    stored = copy.deepcopy(store.kv.data[PREFIX + 'feed:signal-2'])
    Response.status_code = 503
    with pytest.raises(RuntimeError):
        collect(SHOW, store, NOW, session)
    assert store.kv.data[PREFIX + 'feed:signal-2'] == stored
    with pytest.raises(ValueError):
        source_url('https://127.0.0.1/private')


def test_corrupt_or_unreadable_state_never_becomes_a_fresh_baseline(setup):
    store, _ = setup
    run(setup, [1])
    store.kv.data[store.state_key(SHOW)]['seen'] = ['not-an-episode']
    assert run(setup, [1, 2])['failures'] == 1
    store.kv.get = lambda key: dict(success=False, error='HTTP 503')
    assert run(setup, [1, 2])['failures'] == 1


def test_workflow_keeps_mac_collection_and_isolates_no_notification_baseline():
    workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/bilibili.yml').read_text(encoding='utf-8')
    assert 'runs-on: macos-15' in workflow and 'max-parallel: 2' in workflow
    assert '\n  schedule:' not in workflow  # existing dispatcher owns the two daily slots
    assert workflow.count('inputs.drama_baseline_only != true') == 2  # neither Bili job runs during baseline verification
    assert 'python scripts/notify_dramas.py --baseline-only' in workflow
    assert 'AUDIT_ONLY: ${{ inputs.audit_only || inputs.drama_baseline_only || inputs.collect_only }}' in workflow


def test_acknowledged_kv_write_does_not_require_immediate_read_consistency(setup):
    store, _ = setup
    store.kv.get = lambda key: dict(success=True, value='{"previous":true}')
    store.write('tv:drama:test', {'next': True})
    assert store.kv.data['tv:drama:test'] == {'next': True}
    store.kv.fail_key = 'tv:drama:test'
    with pytest.raises(RuntimeError):
        store.write('tv:drama:test', {'next': False})

import copy
from datetime import datetime, timedelta
import sqlite3

import pytest

from core.notification_delivery import BJT
from scripts.notify_bilibili import UploadStore, track_uploads

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=BJT)
OWNER = '450057491'


class Database:
    enabled = True

    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.fail_item_write = False

    def query(self, sql, params=None):
        if self.fail_item_write and 'INSERT INTO bilibili_uploads' in sql:
            return {'success': False}
        try:
            rows = [dict(row) for row in self.db.execute(sql, params or []).fetchall()]
            self.db.commit()
            return {'success': True, 'data': [{'results': rows}]}
        except sqlite3.Error:
            return {'success': False}


class Channel:
    token = 'test-notification-token'
    topic = 'me'

    def __init__(self, outcomes=()):
        self.outcomes = iter(outcomes)
        self.messages = []

    def send(self, message):
        self.messages.append(message)
        outcome = next(self.outcomes)
        message.metadata['pushplus_outcome'] = outcome
        return outcome == 'accepted'


def item(index, published, uid=OWNER):
    return dict(kind='video', id='BV1Qh411j7' + f'{index:02d}', name=f'Video {index}',
                published=int(published.timestamp()), ownerUid=uid)


def snapshot(items, at=NOW, uid=OWNER):
    return dict(schemaVersion=1, uid=uid, authorName='Public author', source='github-actions-grpc',
                authMode='anonymous', fetchedAt=int(at.timestamp()) * 1000, items=items)


def run(store, data, channel=None, at=NOW):
    channel = channel or Channel()
    return track_uploads(list(data), data.get, store, channel, clock=lambda: at, sleep=lambda _: None)


@pytest.fixture
def store():
    return UploadStore(Database())


def test_baseline_and_late_historical_backfill_never_notify(store):
    old = item(1, NOW - timedelta(days=100))
    assert run(store, {OWNER: snapshot([old])}) == dict(owners=1, baselines=1, newObserved=0, delivered=0, failures=0)
    historical = item(2, NOW - timedelta(days=1))
    later = NOW + timedelta(hours=1)
    assert run(store, {OWNER: snapshot([old, historical], later)}, at=later)['delivered'] == 0
    assert len(store.query("SELECT * FROM bilibili_uploads WHERE state='baseline'")) == 2


def test_new_upload_once_title_edits_and_repeated_collections_are_silent(store):
    run(store, {OWNER: snapshot([item(1, NOW - timedelta(days=1))])})
    later = NOW + timedelta(minutes=10)
    data = {OWNER: snapshot([item(2, NOW + timedelta(minutes=1))], later)}
    channel = Channel(['accepted'])
    assert run(store, data, channel, later)['delivered'] == 1
    assert len(channel.messages) == 1
    assert 'https://www.bilibili.com/video/BV1Qh411j702' in channel.messages[0].content
    data[OWNER]['items'][0]['name'] = 'Changed title'
    assert run(store, data, at=later)['delivered'] == 0


def test_successful_pages_are_recorded_before_retrying_only_the_failed_page(store):
    run(store, {OWNER: snapshot([item(0, NOW - timedelta(days=1))])})
    later = NOW + timedelta(hours=1)
    data = {OWNER: snapshot([item(i, NOW + timedelta(minutes=i)) for i in range(1, 8)], later)}
    first = Channel(['accepted'] + ['failed'] * 5)
    result = run(store, data, first, later)
    assert result['delivered'] == 5 and result['failures'] == 1
    second = Channel(['accepted'])
    result = run(store, data, second, later)
    assert result['delivered'] == 2 and result['failures'] == 0
    assert 'Video 1<' not in second.messages[0].content
    assert 'Video 6<' in second.messages[0].content
    assert run(store, data, at=later)['delivered'] == 0


def test_unknown_receipt_is_not_blindly_retried(store):
    run(store, {OWNER: snapshot([item(1, NOW - timedelta(days=1))])})
    later = NOW + timedelta(minutes=10)
    data = {OWNER: snapshot([item(2, NOW + timedelta(minutes=1))], later)}
    channel = Channel(['unknown'])
    assert run(store, data, channel, later)['failures'] == 1
    assert len(channel.messages) == 1
    again = Channel()
    assert run(store, data, again, later)['failures'] == 1
    assert again.messages == []


def test_receipt_survives_failure_to_update_the_module_summary(store, monkeypatch):
    run(store, {OWNER: snapshot([item(1, NOW - timedelta(days=1))])})
    later = NOW + timedelta(minutes=10)
    data = {OWNER: snapshot([item(2, NOW + timedelta(minutes=1))], later)}
    acknowledge = store.acknowledge
    monkeypatch.setattr(store, 'acknowledge', lambda *_: (_ for _ in ()).throw(RuntimeError()))
    channel = Channel(['accepted'])
    assert run(store, data, channel, later)['failures'] == 1
    monkeypatch.setattr(store, 'acknowledge', acknowledge)
    again = Channel()
    assert run(store, data, again, later)['failures'] == 0
    assert again.messages == []


def test_partial_baseline_failure_cannot_turn_history_into_new_uploads(store):
    store.client.fail_item_write = True
    data = {OWNER: snapshot([item(1, NOW - timedelta(days=1))])}
    assert run(store, data)['failures'] == 1
    store.client.fail_item_write = False
    assert run(store, data)['delivered'] == 0


def test_first_snapshot_and_ledger_failures_do_not_touch_other_owners(store):
    uid = '946974'
    data = {OWNER: {'bad': True}, uid: snapshot([item(1, NOW - timedelta(days=1), uid)], uid=uid)}
    result = run(store, data)
    assert result['failures'] == 1 and result['baselines'] == 1 and result['delivered'] == 0


def test_previous_day_failures_do_not_get_republished_as_todays_update(store):
    run(store, {OWNER: snapshot([item(1, NOW - timedelta(days=1))])})
    later = NOW + timedelta(minutes=10)
    data = {OWNER: snapshot([item(2, NOW + timedelta(minutes=1))], later)}
    assert run(store, data, Channel(['failed'] * 5), later)['failures'] == 1
    assert run(store, data, at=NOW + timedelta(days=1))['delivered'] == 0
    assert store.query("SELECT state FROM bilibili_uploads WHERE bvid=?", ['BV1Qh411j702'])[0]['state'] == 'expired'


def test_foreign_duplicate_future_and_unverified_data_do_not_initialize_tracking(store):
    original = snapshot([item(1, NOW - timedelta(days=1))])
    for update in [dict(authMode='cookie'), dict(uid='2'), dict(fetchedAt=0),
                   dict(items=[item(1, NOW + timedelta(hours=1))]),
                   dict(items=[item(1, NOW, '2')]), dict(items=original['items'] * 2)]:
        bad = copy.deepcopy(original)
        bad.update(update)
        assert run(store, {OWNER: bad})['failures'] == 1
    assert store.query('SELECT * FROM bilibili_owners') == []


def test_five_item_digest_escapes_titles_and_old_snapshots_do_not_replace_newer_state(store):
    initial = snapshot([item(1, NOW - timedelta(days=1))])
    run(store, {OWNER: initial})
    later = NOW + timedelta(minutes=10)
    new = item(2, NOW + timedelta(minutes=1))
    new['name'] = '<script>private</script>'
    channel = Channel(['accepted'])
    assert run(store, {OWNER: snapshot([new], later)}, channel, later)['delivered'] == 1
    assert '<script>' not in channel.messages[0].content
    assert run(store, {OWNER: initial}, at=later)['delivered'] == 0
    assert store.query('SELECT last_snapshot_at FROM bilibili_owners')[0]['last_snapshot_at'] == int(later.timestamp()) * 1000

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest

from core import ContentType, Message
from core.engine import Engine
from core.notification_delivery import BJT, EventLedger, deliver_event, deliver_events, recipient_scope

NOW = datetime(2026, 12, 5, 10, 0, tzinfo=BJT)


class Database:
    enabled = True

    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row

    def query(self, sql, params=None):
        try:
            cursor = self.db.execute(sql, params or [])
            result = [dict(row) for row in cursor.fetchall()]
            self.db.commit()
            return {'success': True, 'data': [{'results': result}]}
        except sqlite3.Error as error:
            return {'success': False, 'error': str(error)}


@pytest.fixture
def ledger():
    return EventLedger(Database())


class Channel:
    token = 'fake-token'
    topic = 'stock'

    def __init__(self, outcomes):
        self.outcomes = iter(outcomes)
        self.messages = []

    def send(self, message):
        self.messages.append(message)
        outcome = next(self.outcomes)
        message.metadata['pushplus_outcome'] = outcome
        return outcome == 'accepted'


def send(channel, ledger, events):
    return deliver_events(channel, events,
        lambda selected: Message(title='alert', content=','.join(event['key'] for event in selected)),
        scope='test', ledger=ledger, clock=lambda: NOW, sleep=lambda _: None)


def test_explicit_rejection_retries_today_then_acknowledges(ledger):
    channel = Channel(['failed', 'accepted'])
    assert send(channel, ledger, [{'key': 'a'}])
    assert len(channel.messages) == 2
    assert send(Channel([]), ledger, [{'key': 'a'}])


def test_new_group_contains_only_unacknowledged_events(ledger):
    assert send(Channel(['accepted']), ledger, [{'key': 'a'}, {'key': 'b'}])
    channel = Channel(['accepted'])
    assert send(channel, ledger, [{'key': 'a'}, {'key': 'b'}, {'key': 'c'}])
    assert channel.messages[0].content == 'c'


def test_event_is_atomically_reserved_against_a_concurrent_sender(ledger):
    ledger.ensure()
    ledger.reserve('test', 'a', NOW.date().isoformat())
    assert ledger.claim('test', 'a', NOW.date().isoformat())
    assert not ledger.claim('test', 'a', NOW.date().isoformat())
    with pytest.raises(RuntimeError, match='uncertain'):
        send(Channel([]), ledger, [{'key': 'a'}])


def test_unknown_submission_is_not_retried_or_marked_successful(ledger):
    channel = Channel(['unknown'])
    with pytest.raises(RuntimeError, match='uncertain'):
        send(channel, ledger, [{'key': 'a'}])
    assert len(channel.messages) == 1
    assert ledger.state('test', 'a')['status'] == 'unknown'
    with pytest.raises(RuntimeError, match='uncertain'):
        send(Channel([]), ledger, [{'key': 'a'}])


def test_accepted_page_retries_only_database_write(ledger, monkeypatch):
    actual = ledger.finish_many
    calls = []

    def finish(*args):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError('temporary database failure')
        return actual(*args)

    monkeypatch.setattr(ledger, 'finish_many', finish)
    channel = Channel(['accepted'])
    assert send(channel, ledger, [{'key': 'a'}])
    assert len(channel.messages) == 1 and len(calls) == 2


def test_unconfirmed_receipt_write_blocks_restart(ledger, monkeypatch):
    monkeypatch.setattr(ledger, 'finish_many', lambda *args: (_ for _ in ()).throw(RuntimeError('offline')))
    channel = Channel(['accepted'])
    with pytest.raises(RuntimeError):
        send(channel, ledger, [{'key': 'a'}])
    assert len(channel.messages) == 1
    with pytest.raises(RuntimeError, match='uncertain'):
        send(Channel([]), ledger, [{'key': 'a'}])


def test_retries_are_bounded_and_do_not_cross_beijing_midnight(ledger):
    channel = Channel(['failed'] * 5)
    with pytest.raises(RuntimeError, match='same-day'):
        send(channel, ledger, [{'key': 'a'}])
    assert len(channel.messages) == 5
    with pytest.raises(RuntimeError, match='Past-day'):
        deliver_event(Channel([]), Message(title='x', content='x'), 'a', scope='test',
            ledger=ledger, clock=lambda: NOW + timedelta(days=1), sleep=lambda _: None)


def test_captured_market_day_is_not_reinterpreted_after_midnight(ledger):
    channel = Channel([])
    with pytest.raises(RuntimeError, match='same-day'):
        deliver_event(channel, Message(title='x', content='x'), 'old-day', scope='test',
            ledger=ledger, clock=lambda: NOW, delivery_day='2026-12-04', sleep=lambda _: None)
    assert channel.messages == []


def test_recipient_accounts_and_topics_are_separate():
    first = Channel([])
    scope = recipient_scope(first, 'market')
    second = Channel([])
    second.topic = 'me'
    assert scope != recipient_scope(second, 'market')
    second.topic = 'stock'
    second.token = 'other-token'
    assert scope != recipient_scope(second, 'market')


def test_database_failure_prevents_any_send(ledger, monkeypatch):
    monkeypatch.setattr(ledger.client, 'query', lambda *a: {'success': False})
    channel = Channel([])
    with pytest.raises(RuntimeError):
        send(channel, ledger, [{'key': 'a'}])
    assert channel.messages == []


def test_engine_requires_every_split_page_and_channel_to_succeed(monkeypatch):
    import core.engine as engine_module
    monkeypatch.setattr(engine_module.time, 'sleep', lambda _: None)
    engine = Engine()
    engine.save_output = lambda *args, **kwargs: ''
    engine.splitter.max_length = 3
    engine.register_channel('first', Channel(['accepted', 'failed']))
    assert not engine.run_with_message(Message(title='test', content='abcdef'), 'test')


def test_engine_generic_pushplus_rerun_deduplicates_identical_pages(ledger, monkeypatch):
    import core.notification_delivery as module
    from channels.pushplus import PushPlusChannel
    monkeypatch.setattr(module, 'EventLedger', lambda: ledger)

    class Recorder(PushPlusChannel):
        def __init__(self):
            super().__init__(token='demo-token')
            self.calls = []

        def send(self, message):
            self.calls.append(message)
            return True

    engine = Engine()
    channel = Recorder()
    message = Message(title='test', content='body')
    assert engine._send_channel(channel, message, 'test')
    assert engine._send_channel(channel, message, 'test')
    assert len(channel.calls) == 1


def test_task_planning_does_not_erase_completed_status(monkeypatch):
    import core.task_scheduler as module
    database = sqlite3.connect(':memory:')

    @contextmanager
    def connection():
        yield database

    monkeypatch.setattr(module.core_db, 'get_connection', connection)
    monkeypatch.setattr(module, 'now_bjt', lambda: NOW)
    scheduler = module.TaskScheduler()
    scheduler._record_plan(NOW.date().isoformat(), 'paper', '19:30', True)
    scheduler.record_start('paper')
    scheduler.record_success('paper')
    scheduler._record_plan(NOW.date().isoformat(), 'paper', '19:30', True)
    row = database.execute('SELECT date,status,start_time,end_time FROM task_log').fetchone()
    assert row[0] == '2026-12-05' and row[1] == 'success'
    assert row[2] and row[3]


def test_corrupt_legacy_ledgers_fail_closed():
    from scripts.refresh_market import DailyLedger
    from scripts.notify_game import NotificationLedger
    from core.watchdog import WatchdogStateStore

    class Corrupt:
        enabled = True
        def ensure_table(self, *args):
            pass
        def query(self, *args):
            return {'success': True, 'data': [{'results': [{'value': 'not-json'}]}]}

    for store in [DailyLedger(Corrupt()), NotificationLedger(Corrupt()), WatchdogStateStore(Corrupt())]:
        with pytest.raises(RuntimeError):
            store.load()


def test_standalone_scripts_can_read_existing_dotenv_without_overriding_environment(tmp_path, monkeypatch):
    from core.runtime_env import load_runtime_env
    path = tmp_path / '.env'
    path.write_text('AUDIT_TOKEN="abc#value"\nAUDIT_TIMEOUT=30 # seconds\nAUDIT_KEEP=file\n', encoding='utf-8')
    for key in ['AUDIT_TOKEN', 'AUDIT_TIMEOUT']:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('AUDIT_KEEP', 'workflow')
    load_runtime_env(path)
    import os
    assert os.environ['AUDIT_TOKEN'] == 'abc#value'
    assert os.environ['AUDIT_TIMEOUT'] == '30'
    assert os.environ['AUDIT_KEEP'] == 'workflow'

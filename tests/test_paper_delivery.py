"""Exercise actual filtering, pagination and partial-delivery recovery offline."""
import copy
import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from core import Message
from core.paper_delivery import BJT, PaperDeliveryLedger, deliver_pages, rows
from sources.paper import PaperSource
import sources.paper.source as paper_module

DAY = datetime(2026, 12, 4, 19, 30, tzinfo=BJT)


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

    def ensure_table(self, name, sql):
        self.db.executescript(sql)


@pytest.fixture
def setup(monkeypatch):
    database = Database()
    source = PaperSource(topic='paper', test_mode=True)
    source._ensure_push_seen_table(database)
    ledger = PaperDeliveryLedger(database)
    ledger.ensure()
    monkeypatch.setattr(source, '_delivery_ledger', lambda: ledger)
    monkeypatch.setattr(paper_module, 'now_bjt', lambda: DAY)
    monkeypatch.setattr(source, '_write_run_audit', lambda: None)
    return source, database, ledger


def record(source, title, doi=''):
    return source._build_push_dedupe_identity(
        {'title': title, 'link': f'https://example.org/{title}', 'doi': doi}, 'Optics Express')


def message(source, title):
    item = record(source, title)
    return Message(title=title, content=title, metadata={
        'date': DAY.date().isoformat(), 'paper_delivery': True, 'paper_records': [item]})


class Sender:
    def __init__(self, outcomes):
        self.outcomes = iter(outcomes)
        self.calls = []

    def run_with_message(self, message, *args):
        self.calls.append(message.title)
        outcome = next(self.outcomes)
        message.metadata['pushplus_outcome'] = outcome
        message.metadata['pushplus_receipt'] = 'receipt-' + message.title
        return outcome == 'accepted'


def deliver(source, sender, messages, clock=lambda: DAY):
    return deliver_pages(source, sender, 'paper', messages, sleep=lambda _: None, clock=clock)


def test_success_is_recorded_before_next_page_and_only_failure_retried(setup):
    source, database, ledger = setup
    first, second = message(source, 'first'), message(source, 'second')
    sender = Sender(['accepted', 'failed', 'accepted'])
    original = sender.run_with_message

    def send(msg, *args):
        if msg.title == 'second':
            assert source._fetch_seen_push_keys(database, first.metadata['paper_records'])
        return original(msg, *args)

    sender.run_with_message = send
    assert deliver(source, sender, [first, second]) == 2
    assert sender.calls == ['first', 'second', 'second']
    assert len(rows(database.query("SELECT * FROM paper_push_pages WHERE status='acknowledged'"))) == 2
    # A process restart/rerun does not resend either successful page.
    restarted = Sender([])
    assert deliver(source, restarted, [first, second]) == 2
    assert restarted.calls == []


def test_partial_failure_restart_sends_only_unacknowledged_page(setup):
    source, _, _ = setup
    messages = [message(source, 'first'), message(source, 'second')]
    sender = Sender(['accepted'] + ['failed'] * 5)
    assert deliver(source, sender, messages) == 1
    restarted = Sender(['accepted'])
    assert deliver(source, restarted, messages) == 2
    assert restarted.calls == ['second']


def test_uncertain_submission_is_not_blindly_retried(setup):
    source, _, ledger = setup
    msg = message(source, 'uncertain')
    sender = Sender(['unknown'])
    assert deliver(source, sender, [msg]) == 0
    assert sender.calls == ['uncertain']
    assert set(msg.metadata['paper_records'][0]['dedupe_keys']) <= ledger.recover()
    assert deliver(source, Sender([]), [msg]) == 0


def test_interrupted_submission_is_quarantined_on_restart(setup):
    source, _, ledger = setup
    msg = message(source, 'interrupted')
    page_id, _ = ledger.prepare(msg, msg.metadata['paper_records'])
    assert ledger.claim(page_id)
    assert deliver(source, Sender([]), [msg]) == 0


def test_receipt_write_failure_does_not_resend_accepted_page(setup, monkeypatch):
    source, _, ledger = setup
    real = ledger.save_records
    attempts = []

    def save(*args):
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError('database unavailable')
        return real(*args)

    monkeypatch.setattr(ledger, 'save_records', save)
    sender = Sender(['accepted'])
    assert deliver(source, sender, [message(source, 'first')]) == 1
    assert sender.calls == ['first']
    assert len(attempts) == 3


def test_accepted_receipt_reconciles_aliases_after_restart(setup):
    source, database, ledger = setup
    msg = message(source, 'accepted-before-crash')
    page_id, _ = ledger.prepare(msg, msg.metadata['paper_records'])
    ledger.claim(page_id)
    ledger.record(page_id, 'accepted', 'receipt')
    assert not source._fetch_seen_push_keys(database, msg.metadata['paper_records'])
    assert ledger.recover() == set()
    assert source._fetch_seen_push_keys(database, msg.metadata['paper_records'])


def test_test_recipient_does_not_consume_production_history(setup):
    source, database, ledger = setup
    item = record(source, 'shared')
    PaperDeliveryLedger(database, 'me').save_records([item])
    assert source._fetch_seen_push_keys(database, [item]) == set()
    ledger.save_records([item])
    assert source._fetch_seen_push_keys(database, [item])


def test_historical_backfill_is_idempotent(setup):
    source, database, ledger = setup
    item = record(source, 'history', '10.1000/history')
    ledger.save_records([item], '2026-12-03 19:31:00')
    ledger.save_records([item], '2026-12-04 19:31:00')
    ledger.save_records([item], '2026-12-03 19:31:00')
    saved = rows(database.query('SELECT * FROM paper_push_seen'))
    assert all(row['push_count'] == 1 for row in saved)
    assert all(row['first_pushed_at'] == '2026-12-03 19:31:00' for row in saved)
    assert all(row['last_pushed_at'] == '2026-12-04 19:31:00' for row in saved)


def test_same_doi_with_changed_title_and_source_is_seen(setup):
    source, database, ledger = setup
    ledger.save_records([record(source, 'original', '10.1000/shared')])
    changed = source._build_push_dedupe_identity(
        {'title': 'changed', 'doi': '10.1000/SHARED'}, 'Researcher feed')
    assert source._fetch_seen_push_keys(database, [changed])


def test_doi_in_abstract_reference_is_not_the_papers_identity(setup):
    source, _, _ = setup
    article = {'title': 'New result', 'link': 'https://example.org/new',
               'content': 'We extend the result of https://doi.org/10.1000/cited-paper'}
    assert source._build_push_dedupe_identity(article, 'Optics Express')['doi'] == ''


def test_batch_dedup_matches_doi_across_sources(setup):
    source, _, _ = setup
    incoming = [
        {'title': 'original', 'source_name': 'Optics Express', 'doi': '10.1000/shared'},
        {'title': 'changed', 'source_name': 'Researcher feed', 'doi': '10.1000/shared'},
    ]
    deduped = source._dedupe_current_window_rows(incoming)
    assert len(deduped) == 1
    assert len(deduped[0]['identity']['dedupe_keys']) >= 3


def test_same_editorial_title_with_different_dois_is_not_dropped(setup):
    source, database, ledger = setup
    first = record(source, 'Editorial', '10.1000/first-editorial')
    second = record(source, 'Editorial', '10.1000/second-editorial')
    ledger.save_records([first])
    assert not source._fetch_seen_push_keys(database, [second])
    incoming = [{'title': 'Editorial', 'source_name': 'Optics Express', 'doi': doi}
                for doi in ['10.1000/first-editorial', '10.1000/second-editorial']]
    assert len(source._dedupe_current_window_rows(incoming)) == 2


def test_yesterdays_failed_pages_do_not_spill_into_today(setup, monkeypatch):
    source, _, ledger = setup
    msg = message(source, 'failed-yesterday')
    page_id, _ = ledger.prepare(msg, msg.metadata['paper_records'])
    ledger.record(page_id, 'failed')
    import core.paper_delivery as delivery_module
    monkeypatch.setattr(delivery_module, 'now_bjt', lambda: DAY + timedelta(days=1))
    assert set(msg.metadata['paper_records'][0]['dedupe_keys']) <= ledger.recover()


def test_ledger_read_error_fails_closed(setup, monkeypatch):
    source, database, _ = setup
    monkeypatch.setattr(database, 'query', lambda *args: {'success': False})
    with pytest.raises(RuntimeError, match='refusing'):
        source._fetch_seen_push_keys(database, [record(source, 'first')])


def test_retries_stop_before_beijing_midnight(setup):
    source, _, _ = setup
    msg = message(source, 'late')
    sender = Sender(['failed'])
    late = DAY.replace(hour=23, minute=59, second=55)
    assert deliver(source, sender, [msg], clock=lambda: late) == 0
    assert sender.calls == ['late']
    assert deliver(source, Sender([]), [msg], clock=lambda: DAY + timedelta(days=1)) == 0


def test_query_window_uses_beijing_wall_clock(setup):
    source, database, _ = setup
    database.db.execute('''CREATE TABLE articles (title, first_seen_at, created_at, ingest_finalized_at)''')
    for name, stamp in [('too-old', '2026-12-03 18:29:59'),
                        ('inside', '2026-12-03 18:30:01'),
                        ('today', '2026-12-04 19:00:00'),
                        ('future', '2026-12-04 19:30:01')]:
        database.db.execute('INSERT INTO articles VALUES (?,?,?,?)', [name, stamp, stamp, stamp])
    sql = source._build_d1_article_sql().replace("'now'", "'2026-12-04 11:30:00'")
    assert [row['title'] for row in rows(database.query(sql))] == ['today', 'inside']


def test_final_render_fits_after_indices_labels_and_counts(setup, monkeypatch, tmp_path):
    source, _, _ = setup
    source.MAX_PAGE_SIZE = 11000
    feeds = [{'journal': f'Optical journal {i}', 'data': [
        {'title': f'Fiber laser article {i}-{j} ' + 'x' * 120,
         'link': f'https://example.org/{i}/{j}'} for j in range(33)], 'articles_nu': 33}
        for i in range(5)]
    expected = [art['title'] for feed in feeds for art in feed['data']]
    monkeypatch.setattr(source, '_get_data', lambda: {'paper': copy.deepcopy(feeds)})
    messages = source.run()
    assert len(messages) > 2
    assert all(len(msg.content) <= source.MAX_PAGE_SIZE for msg in messages)
    delivered_titles = [record['title'] for msg in messages for record in msg.metadata['paper_records']]
    assert delivered_titles == expected
    assert sum(msg.metadata['count'] for msg in messages) == 165
    assert all('<html' in msg.content and '</html>' in msg.content for msg in messages)


def test_rerun_after_successful_delivery_is_silent(setup, monkeypatch):
    source, _, ledger = setup
    item = {'title': 'already-sent', 'link': 'https://example.org/already-sent'}
    ledger.save_records([source._build_push_dedupe_identity(item, 'Optics Express')])
    monkeypatch.setattr(source, '_get_data', lambda: {
        'paper': [{'journal': 'Optics Express', 'data': [item], 'articles_nu': 1}]})
    assert source.run() == []


def test_real_d1_selection_excludes_sent_articles(setup, monkeypatch):
    source, database, ledger = setup
    import core.d1_client as d1_module
    monkeypatch.setattr(d1_module, 'D1Client', lambda: database)
    monkeypatch.setattr(source, '_ensure_article_batch_columns', lambda _: None)
    monkeypatch.setattr(source, '_backfill_legacy_article_finalization', lambda _: None)
    monkeypatch.setattr(source, '_count_inflight_rows', lambda _: 0)
    monkeypatch.setattr(source, '_build_d1_article_sql', lambda _: 'SELECT * FROM articles')
    database.db.execute('''CREATE TABLE articles
        (id,title,source_name,source_type,link,doi,created_at,first_seen_at,published_at,content)''')
    for name in ['sent', 'fresh']:
        database.db.execute('INSERT INTO articles VALUES (?,?,?,?,?,?,?,?,?,?)',
            [name, name, 'Optics Express', 'journal', f'https://example.org/{name}',
             f'10.1000/{name}', '2026-12-04 14:30:00', '2026-12-04 14:30:00',
             '2026-12-04 00:00:00', ''])
    ledger.save_records([record(source, 'sent', '10.1000/sent')])
    payload = source._get_data_from_d1()
    assert payload['articles_sum'] == 1
    assert payload['paper'][0]['data'][0]['title'] == 'fresh'
    assert source._run_audit['skippedSeen'] == 1


def test_paper_channel_records_receipt_and_rejects_oversize_before_post(monkeypatch):
    from channels.pushplus import PushPlusChannel
    import requests
    channel = PushPlusChannel(token='fake-token', topic='paper')
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {'code': 200, 'data': 'server-receipt'}

    def post(*args, **kwargs):
        calls.append(json.loads(kwargs['data']))
        return Response()

    monkeypatch.setattr(requests, 'post', post)
    msg = Message(title='paper', content='ok', metadata={
        'paper_delivery': True, 'disable_split': True, 'date': DAY.date().isoformat()})
    assert channel.send(msg)
    assert msg.metadata['pushplus_receipt'] == 'server-receipt'
    assert calls[0]['timestamp'] == int((DAY.replace(hour=0, minute=0) + timedelta(days=1)).timestamp() * 1000) - 1
    msg.content = 'x' * 19801
    assert not channel.send(msg)
    assert len(calls) == 1


@pytest.mark.parametrize('exception,outcome', [('ConnectTimeout', 'failed'), ('ReadTimeout', 'unknown')])
def test_channel_distinguishes_rejected_connection_from_uncertain_response(monkeypatch, exception, outcome):
    from channels.pushplus import PushPlusChannel
    import requests

    def post(*args, **kwargs):
        raise getattr(requests, exception)('simulated network failure')

    monkeypatch.setattr(requests, 'post', post)
    msg = Message(title='paper', content='test', metadata={
        'paper_delivery': True, 'disable_split': True, 'date': DAY.date().isoformat()})
    assert not PushPlusChannel(token='fake-token').send(msg)
    assert msg.metadata['pushplus_outcome'] == outcome


def test_engine_entrypoint_uses_page_delivery_and_requires_all_pages():
    from core.engine import Engine

    class Source:
        def run(self):
            return [Message(title='first', content='a'), Message(title='second', content='b')]

        def deliver_messages(self, engine, name, messages, channels):
            assert name == 'paper'
            assert channels == ['pushplus']
            return 1

    engine = Engine()
    engine.register_source('paper', Source())
    assert engine.run_source('paper', ['pushplus']) is False


def test_public_artifact_summary_excludes_papers_and_receipt(setup, monkeypatch, tmp_path):
    _, _, ledger = setup
    import core.paper_delivery as delivery_module
    monkeypatch.setattr(delivery_module, '__file__', str(tmp_path / 'core/paper_delivery.py'))
    ledger.journal('test-page', 'accepted', [{'title': 'private-title'}], 'private-receipt')
    status_path = tmp_path / 'output/paper/audit/status_test-page.json'
    status = json.loads(status_path.read_text(encoding='utf-8'))
    assert status['paperCount'] == 1
    assert 'records' not in status and 'receipt' not in status
    assert 'private-title' not in status_path.read_text(encoding='utf-8')

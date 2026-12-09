"""Exercise tag persistence, stale evidence, unchanged keywords and bounded runs."""
import io
import json
import sqlite3
import tempfile
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from core.paper_labels import PaperLabelStore, annotate_items, refresh_snapshot
from core.paper_review import BJT, ReviewStore, prepare, validate


def database():
    connection = sqlite3.connect(':memory:')
    connection.row_factory = sqlite3.Row
    def query(sql, params):
        cursor = connection.execute(sql, params)
        rows = [dict(row) for row in cursor.fetchall()]
        connection.commit()
        return {'success': True, 'data': [{'results': rows}]}
    store = ReviewStore(query)
    store.ensure()
    return connection, query, store


def item(identity='one', content='SBS suppression in a CW Yb amplifier: measured output 2 kW.'):
    return prepare([{'id': identity, 'title': 'SBS amplifier', 'content': content,
                     'doi': '10.1000/EXAMPLE', 'source_name': 'test',
                     'first_seen_at': '2026-12-09 08:00:00'}])[0]


def review(unit, status='candidate', grade='A'):
    return validate({'reviews': [{'id': unit['id'], 'status': status,
        'proposedGrade': grade if status == 'candidate' else None, 'reason': '基于所提供摘要的标签建议',
        'summary': '输入摘要中的方法与结果。' if status == 'candidate' else '', 'missing': []}]}, [unit])


def completed(store, unit, status='candidate', grade='A'):
    batch = store.claim([unit], '2026-12-09', 18)
    assert batch
    store.finish(batch, review(unit, status, grade))
    return batch


def test_paid_results_materialize_idempotently_without_extra_api_or_quota():
    _, query, store = database()
    unit = item()
    completed(store, unit)
    labels = PaperLabelStore(query)
    with patch('requests.post') as post:
        assert labels.sync_completed() == 1
        assert labels.sync_completed() == 0
        post.assert_not_called()
    records, status = labels.labels()
    assert status == 'available'
    assert records['one']['tags'] == ['A']
    assert records['one']['grade'] == 'A'
    assert store.calls_today('2026-12-09') == 1
    saved = labels.rows('SELECT * FROM paper_abc_labels')[0]
    assert saved['paper_key'] == 'doi:10.1000/example'
    assert records['one']['title'] == unit['title']  # Persists beyond RSS retention.
    assert 'canonicalGrade' not in records['one']
    assert labels.labels(['unrelated'])[0] == {}


def test_failed_tag_projection_is_repaired_from_paid_cache_without_model_call():
    _, query, store = database()
    completed(store, item())
    def fail_projection(sql, params):
        if sql.startswith('INSERT INTO paper_abc_labels'):
            return {'success': False}
        return query(sql, params)
    import pytest
    with patch('requests.post') as post:
        with pytest.raises(RuntimeError):
            PaperLabelStore(fail_projection).sync_completed()
        assert store.rows('SELECT * FROM paper_abc_sync') == []
        assert PaperLabelStore(query).sync_completed() == 1
        post.assert_not_called()
    assert store.calls_today('2026-12-09') == 1


def test_corrupt_tag_record_cannot_create_a_display_grade():
    _, query, store = database()
    completed(store, item())
    labels = PaperLabelStore(query)
    labels.sync_completed()
    labels.rows("UPDATE paper_abc_labels SET label_json='[]'")
    import pytest
    with pytest.raises(RuntimeError):
        labels.labels()


def test_keywords_are_unchanged_and_stale_or_missing_results_have_no_grade():
    _, query, store = database()
    unit = item()
    completed(store, unit)
    labels = PaperLabelStore(query)
    labels.sync_completed()
    records, availability = labels.labels()
    snapshot = {'items': [{'id': 'one', 'keywords': ['SBS'], 'reviewFingerprint': unit['fingerprint']}],
                'meta': {'generatedAt': '2026-12-09T10:30:17Z', 'etag': 'before'}}
    updated = refresh_snapshot(snapshot, records, availability)
    assert snapshot['items'][0] == {'id': 'one', 'keywords': ['SBS'], 'reviewFingerprint': unit['fingerprint']}
    assert updated['items'][0]['keywords'] == ['SBS']
    assert updated['items'][0]['abcTags'] == ['A']
    assert updated['meta']['generatedAt'] == snapshot['meta']['generatedAt']
    assert updated['meta']['etag'] != 'before'
    assert updated['meta']['abcLabels']['tagged'] == 1
    changed = item(content='New evidence changes the previous conclusion.')
    rows = [{'id': 'one', 'keywords': ['SBS'], 'reviewFingerprint': changed['fingerprint']},
            {'id': 'new', 'keywords': [], 'reviewFingerprint': 'unreviewed'}]
    annotate_items(rows, records)
    assert rows[0]['abcReview']['status'] == 'stale'
    assert rows[0]['abcGrade'] is None and rows[0]['abcTags'] == []
    assert rows[1]['abcReview']['status'] == 'unreviewed'


def test_pending_and_excluded_never_receive_tags_and_newer_review_replaces_old():
    _, query, store = database()
    original = item()
    completed(store, original)
    labels = PaperLabelStore(query)
    labels.sync_completed()
    changed = item(content='Updated abstract lacks the needed evidence.')
    completed(store, changed, 'pending')
    excluded = item('excluded')
    completed(store, excluded, 'exclude')
    labels.sync_completed()
    records, _ = labels.labels()
    assert records['one']['status'] == 'pending'
    assert records['one']['tags'] == [] and records['one']['grade'] is None
    assert records['excluded']['tags'] == []
    assert len(store.completed()) == 3  # All earlier evidence/results retained.


def test_ingest_snapshot_joins_tags_without_changing_keywords_or_article_order():
    import scripts.fetch_to_d1 as ingest
    _, query, store = database()
    source = {'id': 'one', 'title': 'SBS amplifier', 'content': 'SBS amplifier 2 kW.',
              'doi': '10.1000/EXAMPLE', 'source_name': 'test', 'source_type': 'journal',
              'first_seen_at': '2026-12-09 08:00:00', 'created_at': '2026-12-09 08:00:00'}
    unit = prepare([source])[0]
    completed(store, unit)
    PaperLabelStore(query).sync_completed()
    with patch.object(ingest, 'query_rows', return_value=[source]), \
         patch.object(ingest, 'get_keyword_pool', return_value=['SBS']), \
         patch.object(ingest, 'fetch_article_metadata', side_effect=AssertionError('No extra source fetch')):
        result = ingest.build_optics_snapshot(Mock(query=query))
    assert [row['id'] for row in result['items']] == ['one']
    assert result['items'][0]['keywords'] == ['SBS']
    assert result['items'][0]['abcTags'] == ['A']
    assert result['items'][0]['reviewFingerprint'] == unit['fingerprint']


def test_snapshot_reader_does_not_initialize_tag_or_paid_tables():
    connection = sqlite3.connect(':memory:')
    connection.row_factory = sqlite3.Row
    def query(sql, params):
        assert sql.startswith('SELECT ')
        return {'success': True, 'data': [{'results': [dict(r) for r in connection.execute(sql, params)]}]}
    assert PaperLabelStore(query).labels() == ({}, 'not_initialized')


def test_export_refreshes_cached_snapshot_without_model_or_keyword_changes():
    from scripts.export_paper_labels import main
    _, query, store = database()
    unit = item()
    completed(store, unit)
    PaperLabelStore(query).sync_completed()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'snapshot.json'
        path.write_text(json.dumps({'items': [{'id': 'one', 'keywords': ['SBS'],
            'reviewFingerprint': unit['fingerprint']}], 'meta': {'generatedAt': 'unchanged'}}), encoding='utf-8')
        client = Mock(enabled=False)
        with patch('sys.argv', ['export', '--snapshot', str(path)]), \
             patch('scripts.export_paper_labels.D1Client', return_value=Mock(query=query)), \
             patch('scripts.export_paper_labels.CloudflareKVClient', return_value=client), \
             patch('dotenv.load_dotenv'), patch('requests.post') as post, redirect_stdout(io.StringIO()):
            assert main() == 0
            post.assert_not_called()
            client.get.assert_not_called()
            client.put.assert_not_called()
        saved = json.loads(path.read_text(encoding='utf-8'))
        assert saved['items'][0]['keywords'] == ['SBS'] and saved['items'][0]['abcTags'] == ['A']
        assert saved['meta']['generatedAt'] == 'unchanged'


def test_per_run_two_calls_still_work_after_previous_ten_daily_reservations():
    from scripts.review_papers import main
    connection, query, store = database()
    for index in range(10):
        assert store.claim([item('history-' + str(index))], '2026-12-09', 18)
    gate_time = [1000]
    connection.create_function('unixepoch', 0, lambda: gate_time[0])
    def advance(seconds):
        gate_time[0] += seconds
    def response(identity):
        result = Mock(status_code=200)
        result.json.return_value = {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [
            {'text': json.dumps({'reviews': [{'id': identity, 'status': 'exclude', 'proposedGrade': None,
              'reason': '无关', 'summary': '', 'missing': []}]})}]}}]}
        return result
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'rows.json'
        output = Path(directory) / 'out' / 'latest.json'
        path.write_text(json.dumps([{'id': name} for name in ['one', 'two', 'three']]), encoding='utf-8')
        args = ['review', '--execute', '--no-dotenv', '--from-file', str(path), '--output', str(output),
                '--max-calls', '2', '--batch-size', '1']
        with patch('sys.argv', args), patch('core.d1_client.D1Client', return_value=Mock(query=query)), \
             patch.dict('os.environ', {'GEMINI_API_KEY': 'fixture'}, clear=True), \
             patch('dotenv.load_dotenv') as dotenv, patch('scripts.review_papers.datetime') as clock, \
             patch('scripts.review_papers.time.sleep', side_effect=advance), \
             patch('requests.post', side_effect=[response('one'), response('two')]) as post, \
             redirect_stdout(io.StringIO()):
            clock.now.return_value = datetime(2026, 12, 9, 18, tzinfo=BJT)
            assert main() == 2  # One row remains; no false coverage success.
            assert post.call_count == 2
            dotenv.assert_not_called()
        assert store.calls_today('2026-12-09') == 12
        result = json.loads(output.read_text(encoding='utf-8'))
        assert result['reviewedRows'] == 2 and result['remainingRows'] == 1
        assert result['labelsUpdated'] == 2 and result['scope'] == 'push_abc_labels'


def test_workflows_embed_tagging_after_ingestion_without_daily_review_cron():
    import yaml
    root = Path(__file__).resolve().parents[1]
    rss = yaml.safe_load((root / '.github/workflows/rss_fetch.yml').read_text(encoding='utf-8'))
    manual = yaml.safe_load((root / '.github/workflows/paper-review.yml').read_text(encoding='utf-8'))
    manual_triggers = manual.get('on', manual.get(True))
    assert 'schedule' not in manual_triggers
    steps = rss['jobs']['fetch-and-store']['steps']
    ids = {step.get('id'): index for index, step in enumerate(steps) if step.get('id')}
    assert ids['ingest'] < ids['abc-tags'] < ids['abc-snapshot']
    tag = steps[ids['abc-tags']]
    assert tag['continue-on-error'] is True
    assert '--max-calls 2' in tag['run'] and '--no-dotenv' in tag['run']
    assert 'steps.ingest.outcome' in tag['if']

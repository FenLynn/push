import json
import sqlite3
import unittest
import tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextlib import redirect_stdout
from datetime import datetime
import io
from unittest.mock import patch, Mock
from core.paper_review import prepare, batches, validate, ReviewStore


class ReviewTests(unittest.TestCase):
    def item(self, identity='one', content='Official abstract: Yb fiber amplifier with 2 kW output'):
        return prepare([{'id': identity, 'title': 'paper', 'content': content}])[0]

    def test_all_rows_including_no_keyword_no_abstract(self):
        rows = [{'id': str(i), 'title': 'biology' if i % 2 else 'fiber', 'content': ''} for i in range(105)]
        units = prepare(rows)
        chunks = batches(units)
        self.assertEqual([len(b) for b in chunks], [40, 40, 25])
        self.assertEqual({i['id'] for b in chunks for i in b}, {r['id'] for r in rows})

    def test_no_hiding_input_truncation(self):
        item = self.item(content='x' * 4000)
        self.assertTrue(item['contentTruncated'])
        self.assertEqual(len(item['content']), 3000)

    def test_strict_coverage_and_metadata_pending(self):
        item = self.item(content='')
        row = {'id': 'one', 'status': 'candidate', 'proposedGrade': 'A', 'reason': 'r', 'summary': 's', 'missing': []}
        result = validate({'reviews': [row]}, [item])
        self.assertNotIn('canonicalGrade', result[0])
        self.assertNotIn('officialVerificationRequired', result[0])
        self.assertEqual(result[0]['scope'], 'push_abc_labels')
        self.assertIsNone(result[0]['proposedGrade'])
        self.assertEqual(result[0]['status'], 'pending')
        with self.assertRaises(ValueError):
            validate({'reviews': []}, [item])
        with self.assertRaises(ValueError):
            validate({'reviews': [dict(row, id='wrong')]}, [item])

    def test_changed_evidence_changes_fingerprint_not_collection_clock(self):
        self.assertNotEqual(self.item()['fingerprint'], self.item(content='new evidence')['fingerprint'])
        self.assertEqual(self.item()['fingerprint'], self.item()['fingerprint'])

    def test_atomic_budget_and_uncertain_no_resend(self):
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        def query(sql, params):
            cursor = db.execute(sql, params)
            rows = [dict(r) for r in cursor.fetchall()]
            db.commit()
            return {'success': True, 'data': [{'results': rows}]}
        store = ReviewStore(query)
        store.ensure()
        first = self.item()
        key = store.claim([first], '2026-12-09', 1)
        self.assertTrue(key)
        self.assertIsNone(store.claim([first], '2026-12-09', 1))
        self.assertIn(first['fingerprint'], store.blocked_fingerprints())
        self.assertIsNone(store.claim([self.item('two')], '2026-12-09', 1))
        result = {'fingerprint': first['fingerprint'], 'id': first['id']}
        store.finish(key, [result])
        self.assertEqual(store.completed()[first['fingerprint']], result)
        self.assertNotIn(first['fingerprint'], store.blocked_fingerprints())

    def test_gemini_batch_one_request_no_secret_in_url(self):
        from scripts.review_papers import model_call
        items = [self.item('one'), self.item('two')]
        output = {'reviews': [{'id': i['id'], 'status': 'exclude', 'proposedGrade': None,
            'reason': '无关', 'summary': '', 'missing': []} for i in items]}
        response = Mock(status_code=200)
        response.json.return_value = {'candidates': [{'finishReason': 'STOP',
            'content': {'parts': [{'text': json.dumps(output)}]}}], 'usageMetadata': {'totalTokenCount': 50}}
        with patch('requests.post', return_value=response) as post:
            reviews, receipt = model_call(items, {'provider': 'gemini', 'model': 'gemini-3.8-flash', 'api_key': 'fixture-secret'})
            self.assertEqual(len(reviews), 2)
            self.assertEqual(post.call_count, 1)
            self.assertFalse(post.call_args.kwargs['allow_redirects'])
            self.assertNotIn('fixture-secret', post.call_args.args[0])
            self.assertEqual(receipt['usage']['totalTokenCount'], 50)

    def test_gemini_failure_never_falls_back(self):
        from scripts.review_papers import model_call, review_settings
        with patch('requests.post', return_value=Mock(status_code=429)) as post:
            with self.assertRaises(RuntimeError):
                model_call([self.item()], {'provider': 'gemini', 'model': 'gemini-3.8-flash', 'api_key': 'fixture'})
            self.assertEqual(post.call_count, 1)
        with patch.dict('os.environ', {'GEMINI_API_KEY': ''}, clear=True), patch('requests.post') as post:
            with self.assertRaises(RuntimeError):
                review_settings()
            post.assert_not_called()

    def test_http_failure_receipt_is_scrubbed_and_persisted_without_refund(self):
        from scripts.review_papers import model_call, GeminiHTTPError
        key = 'AIzaFixtureSecret123'
        response = Mock(status_code=503)
        response.json.return_value = {'error': {'status': 'UNAVAILABLE',
            'message': 'Overloaded ' + key + ' https://example.test/?key=' + key}}
        with patch('requests.post', return_value=response) as post:
            with self.assertRaises(GeminiHTTPError) as caught:
                model_call([self.item()], {'provider': 'gemini', 'model': 'gemini-3.8-flash', 'api_key': key})
            self.assertEqual(post.call_count, 1)
        receipt = caught.exception.receipt
        self.assertEqual(receipt['providerStatus'], 'UNAVAILABLE')
        self.assertNotIn(key, json.dumps(receipt))
        self.assertNotIn('example.test', json.dumps(receipt))
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        def query(sql, params):
            cursor = db.execute(sql, params)
            rows = [dict(r) for r in cursor.fetchall()]
            db.commit()
            return {'success': True, 'data': [{'results': rows}]}
        store = ReviewStore(query)
        store.ensure()
        item = self.item()
        batch = store.claim([item], '2026-12-09', 18)
        store.record_failure(batch, receipt)
        self.assertEqual(store.calls_today('2026-12-09'), 1)
        self.assertIn(item['fingerprint'], store.blocked_fingerprints())
        row = store.rows('SELECT * FROM paper_review_batches WHERE batch_id=?', [batch])[0]
        self.assertEqual(row['status'], 'started')
        self.assertEqual(json.loads(row['output_json'])['failureReceipt'], receipt)

    def test_hard_daily_cap_cannot_be_raised_and_counts_uncertain(self):
        from core.paper_review import DAILY_REQUEST_HARD_LIMIT
        self.assertEqual(DAILY_REQUEST_HARD_LIMIT, 18)
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        def query(sql, params):
            cursor = db.execute(sql, params)
            rows = [dict(r) for r in cursor.fetchall()]
            db.commit()
            return {'success': True, 'data': [{'results': rows}]}
        worker_one, worker_two = ReviewStore(query), ReviewStore(query)
        worker_one.ensure()
        for i in range(18):
            worker = worker_one if i % 2 else worker_two
            self.assertTrue(worker.claim([self.item(str(i))], '2026-12-09', 999999))
        # Started/uncertain requests consume the quota even if no success recorded.
        self.assertEqual(worker_two.calls_today('2026-12-09'), 18)
        self.assertIsNone(worker_one.claim([self.item('nineteenth')], '2026-12-09', 999999))
        self.assertIsNone(worker_two.claim([self.item('manual-pilot')], '2026-12-09', 18))
        # A Beijing midnight must not bypass the provider's Pacific daily quota.
        self.assertIsNone(worker_two.claim([self.item('next-day')], '2026-12-10', 18))
        db.execute("UPDATE paper_review_batches SET updated_at=datetime('now','-26 hours')")
        self.assertTrue(worker_two.claim([self.item('next-day')], '2026-12-10', 18))

    def test_operator_http503_release_preserves_quota_and_input(self):
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        def query(sql, params):
            cursor = db.execute(sql, params)
            rows = [dict(r) for r in cursor.fetchall()]
            db.commit()
            return {'success': True, 'data': [{'results': rows}]}
        store = ReviewStore(query)
        store.ensure()
        item = self.item()
        key = store.claim([item], '2026-12-09', 18)
        with self.assertRaises(ValueError):
            store.authorize_http_retry(key, 504, 'https://github.com/FenLynn/push/actions/runs/123')
        released = store.authorize_http_retry(key, 503, 'https://github.com/FenLynn/push/actions/runs/123')
        self.assertNotIn(item['fingerprint'], store.blocked_fingerprints())
        self.assertEqual(store.calls_today('2026-12-09'), 1)
        preserved = store.rows('SELECT * FROM paper_review_batches WHERE batch_id=?', [released])[0]
        self.assertEqual(json.loads(preserved['input_json']), [item])
        self.assertFalse(json.loads(preserved['output_json'])['quotaRefunded'])
        self.assertIsNone(store.claim([item], '2026-12-09', 1))
        self.assertEqual(store.claim([item], '2026-12-09', 18), key)
        self.assertEqual(store.calls_today('2026-12-09'), 2)

    def test_checkpoint_failure_prevents_reservation(self):
        store = ReviewStore(lambda sql, params: {'success': False})
        with self.assertRaises(RuntimeError):
            store.claim([self.item()], '2026-12-09', 18)

    def test_user_authorized_unknown_retry_preserves_quota_and_unknown_outcome(self):
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        def query(sql, params):
            cursor = db.execute(sql, params)
            rows = [dict(r) for r in cursor.fetchall()]
            db.commit()
            return {'success': True, 'data': [{'results': rows}]}
        store = ReviewStore(query)
        store.ensure()
        item = self.item()
        batch = store.claim([item], '2026-12-09', 18)
        note = 'User explicitly approves repeat billing while keeping every previous paid reservation.'
        run = 'https://github.com/FenLynn/push/actions/runs/123'
        self.assertEqual(store.recover_overloaded(), 0)
        with self.assertRaises(ValueError):
            store.authorize_uncertain_retry(batch, run, '')
        self.assertIn(item['fingerprint'], store.blocked_fingerprints())
        released = store.authorize_uncertain_retry(batch, run, note)
        self.assertEqual(store.calls_today('2026-12-09'), 1)
        self.assertNotIn(item['fingerprint'], store.blocked_fingerprints())
        row = store.rows('SELECT * FROM paper_review_batches WHERE batch_id=?', [released])[0]
        self.assertEqual(json.loads(row['input_json']), [item])
        self.assertEqual(row['day'], '2026-12-09')
        audit = json.loads(row['output_json'])
        self.assertEqual(audit['originalOutcome'], 'unknown')
        self.assertFalse(audit['quotaRefunded'])
        self.assertNotIn('httpStatus', audit)
        with self.assertRaises(RuntimeError):
            store.authorize_uncertain_retry(batch, run, note)
        self.assertIsNone(store.claim([item], '2026-12-09', 1))
        self.assertEqual(store.claim([item], '2026-12-09', 18), batch)
        self.assertEqual(store.calls_today('2026-12-09'), 2)

    def test_shared_gate_spaces_actual_calls_and_never_expires_crashed_owner(self):
        from core.paper_review import MINUTE_REQUEST_HARD_LIMIT, REQUEST_SPACING_SECONDS
        self.assertEqual(MINUTE_REQUEST_HARD_LIMIT, 4)
        self.assertEqual(REQUEST_SPACING_SECONDS, 17)
        clock = [1000]
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        db.create_function('unixepoch', 0, lambda: clock[0])
        def query(sql, params):
            cursor = db.execute(sql, params)
            rows = [dict(r) for r in cursor.fetchall()]
            db.commit()
            return {'success': True, 'data': [{'results': rows}]}
        one, two = ReviewStore(query), ReviewStore(query)
        one.ensure()
        self.assertEqual(one.acquire_gate('one'), 0)
        with self.assertRaises(RuntimeError):
            two.acquire_gate('two')
        clock[0] += 86400  # A suspended process can still send: never steal its lock.
        with self.assertRaises(RuntimeError):
            two.acquire_gate('two')
        one.release_gate('one')
        self.assertEqual(two.acquire_gate('two'), 17)
        clock[0] += 16
        self.assertEqual(two.acquire_gate('two'), 1)
        clock[0] += 1
        self.assertEqual(two.acquire_gate('two'), 0)
        with self.assertRaises(RuntimeError):
            one.release_gate('wrong-owner')
        two.release_gate('two')
        starts = []
        for index in range(18):
            clock[0] += 17
            worker = one if index % 2 else two
            owner = str(index)
            self.assertEqual(worker.acquire_gate(owner), 0)
            starts.append(clock[0])
            worker.release_gate(owner)
        for start in starts:
            self.assertLessEqual(sum(start <= t < start + 60 for t in starts), 4)

    def test_gate_database_failure_stops_before_http(self):
        store = ReviewStore(lambda sql, params: {'success': False})
        with patch('requests.post') as post:
            with self.assertRaises(RuntimeError):
                store.acquire_gate('owner')
            post.assert_not_called()

    def test_only_confirmed_overload_requeues_after_cooldown_without_refund(self):
        from core.paper_review import OVERLOAD_COOLDOWN_SECONDS
        self.assertEqual(OVERLOAD_COOLDOWN_SECONDS, 3600)
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        def query(sql, params):
            cursor = db.execute(sql, params)
            rows = [dict(r) for r in cursor.fetchall()]
            db.commit()
            return {'success': True, 'data': [{'results': rows}]}
        store = ReviewStore(query)
        store.ensure()
        cases = [('overload', {'httpStatus': 503, 'providerStatus': 'UNAVAILABLE'}),
                 ('too-recent', {'httpStatus': 503, 'providerStatus': 'UNAVAILABLE'}),
                 ('unknown', None), ('quota', {'httpStatus': 429, 'providerStatus': 'RESOURCE_EXHAUSTED'}),
                 ('other503', {'httpStatus': 503})]
        for name, receipt in cases:
            batch = store.claim([self.item(name)], '2026-12-09', 18)
            if receipt:
                store.record_failure(batch, receipt)
            if name != 'too-recent':
                db.execute("UPDATE paper_review_batches SET updated_at=datetime('now','-2 hours') WHERE batch_id=?", [batch])
                db.commit()
        self.assertEqual(store.recover_overloaded(), 1)
        self.assertEqual(store.recover_overloaded(), 0)
        self.assertEqual(store.calls_today('2026-12-09'), 5)
        blocked = store.blocked_fingerprints()
        self.assertNotIn(self.item('overload')['fingerprint'], blocked)
        for name, _ in cases[1:]:
            self.assertIn(self.item(name)['fingerprint'], blocked)
        self.assertTrue(store.claim([self.item('overload')], '2026-12-09', 18))
        self.assertEqual(store.calls_today('2026-12-09'), 6)

    def test_concurrent_database_claims_cannot_exceed_eighteen(self):
        with tempfile.TemporaryDirectory() as directory:
            database = str(Path(directory) / 'quota.db')
            def query(sql, params):
                with closing(sqlite3.connect(database, timeout=20)) as connection, connection:
                    connection.row_factory = sqlite3.Row
                    cursor = connection.execute(sql, params)
                    return {'success': True, 'data': [{'results': [dict(row) for row in cursor.fetchall()]}]}
            ReviewStore(query).ensure()
            def claim(index):
                return ReviewStore(query).claim([self.item(str(index))], '2026-12-09', 999999)
            with ThreadPoolExecutor(max_workers=12) as workers:
                reserved = list(workers.map(claim, range(40)))
            self.assertEqual(sum(key is not None for key in reserved), 18)
            self.assertEqual(ReviewStore(query).calls_today('2026-12-09'), 18)

    def test_cli_resumes_overload_later_without_resending_completed_papers(self):
        from core.paper_review import BJT
        from scripts.review_papers import main
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        gate_time = [1000000]
        db.create_function('unixepoch', 0, lambda: gate_time[0])
        def advance_clock(seconds):
            gate_time[0] += seconds
        def query(sql, params):
            cursor = db.execute(sql, params)
            rows = [dict(r) for r in cursor.fetchall()]
            db.commit()
            return {'success': True, 'data': [{'results': rows}]}
        def success(identity):
            response = Mock(status_code=200)
            response.json.return_value = {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [
                {'text': json.dumps({'reviews': [{'id': identity, 'status': 'exclude', 'proposedGrade': None,
                    'reason': '无关', 'summary': '', 'missing': []}]})}]}}]}
            return response
        failure = Mock(status_code=503)
        failure.json.return_value = {'error': {'status': 'UNAVAILABLE', 'message': 'High demand'}}
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.json'
            output = Path(directory) / 'results' / 'latest.json'
            source.write_text(json.dumps([{'id': 'one'}, {'id': 'two'}]), encoding='utf-8')
            arguments = ['review_papers.py', '--execute', '--from-file', str(source),
                         '--output', str(output), '--batch-size', '1', '--max-calls', '18']
            with patch('core.d1_client.D1Client', return_value=Mock(query=query)), \
                 patch('dotenv.load_dotenv', return_value=False), \
                 patch.dict('os.environ', {'GEMINI_API_KEY': 'fixture'}, clear=True), \
                 patch('sys.argv', arguments), patch('scripts.review_papers.datetime') as clock, \
                 patch('scripts.review_papers.time.sleep', side_effect=advance_clock), \
                 patch('requests.post') as post, redirect_stdout(io.StringIO()):
                clock.now.return_value = datetime(2026, 12, 9, 18, tzinfo=BJT)
                post.side_effect = [success('one'), failure]
                self.assertEqual(main(), 2)
                self.assertEqual(post.call_count, 2)
                first_report = json.loads(output.read_text(encoding='utf-8'))
                self.assertEqual(first_report['reviewedRows'], 1)
                self.assertTrue(first_report['apiFailure'])
                post.reset_mock()
                self.assertEqual(main(), 2)
                post.assert_not_called()  # No paid retry during the cooldown.
                db.execute("UPDATE paper_review_batches SET updated_at=datetime('now','-2 hours') WHERE status='started'")
                db.commit()
                post.side_effect = [success('two')]
                self.assertEqual(main(), 0)
                self.assertEqual(post.call_count, 1)
                sent = json.loads(post.call_args.kwargs['json']['contents'][0]['parts'][0]['text'])
                self.assertEqual([row['id'] for row in sent['papers']], ['two'])
                report = json.loads(output.read_text(encoding='utf-8'))
                self.assertTrue(report['coverageComplete'])
                self.assertEqual(report['reviewedRows'], 2)
                self.assertEqual(report['overloadedBatchesRequeued'], 1)
                self.assertEqual(ReviewStore(query).calls_today('2026-12-09'), 3)


if __name__ == '__main__':
    unittest.main()

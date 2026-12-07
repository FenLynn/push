"""A failed source must not skip unrelated collections, nor silently turn green."""
from pathlib import Path
import json
import tempfile
from types import SimpleNamespace
import unittest
from scripts.run_valuation_update import run_update


class WorkflowIsolationTests(unittest.TestCase):
    def test_independent_sources_run_before_failure_is_reported(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/macro-core-kv.yml').read_text(encoding='utf-8')
        for step in ('valuations', 'pig', 'remaining', 'native', 'history', 'staging', 'official'):
            self.assertIn(f'id: {step}\n        continue-on-error: true', workflow)
            self.assertIn(f"steps.{step}.outcome == 'failure'", workflow)
        self.assertLess(workflow.index('id: native'), workflow.index('id: official'))
        self.assertLess(workflow.index('id: official'), workflow.index('Report collection failures'))
        self.assertIn('exit 1', workflow.split('Report collection failures', 1)[1])

    def test_only_manifest_conflict_gets_one_bounded_fresh_collection_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / 'coverage.json'
            calls, sleeps = [], []
            def run(command):
                calls.append(command)
                self.assertFalse(report.exists(), 'Each attempt requires a fresh report')
                report.write_text(json.dumps({'status': 'publication_pending', 'retainedPreviousManifest': True,
                    'errors': {'publication': 'Concurrent valuation writer; previous manifest retained'}}), encoding='utf-8')
                return SimpleNamespace(returncode=1 if len(calls) == 1 else 0)
            self.assertEqual(run_update(['--report', str(report), '--write-budget', '100'], run, sleeps.append), 0)
            self.assertEqual(len(calls), 2)
            self.assertEqual(sleeps, [20])
            self.assertEqual(calls[0], calls[1])

    def test_quotas_source_errors_and_repeated_conflicts_are_not_hidden(self):
        for error in ('KV free usage limit', 'HTTP 403', 'Valuation write budget deferred',
                      'Concurrent valuation writer; previous manifest retained'):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as folder:
                report = Path(folder) / 'coverage.json'
                calls, sleeps = [], []
                def run(command):
                    calls.append(command)
                    report.write_text(json.dumps({'status': 'publication_pending', 'retainedPreviousManifest': True,
                        'errors': {'publication': error}}), encoding='utf-8')
                    return SimpleNamespace(returncode=1)
                self.assertEqual(run_update(['--report', str(report)], run, sleeps.append), 1)
                expected = 2 if error.startswith('Concurrent') else 1
                self.assertEqual(len(calls), expected)
                self.assertEqual(len(sleeps), expected - 1)

    def test_stale_report_cannot_retry_a_new_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / 'coverage.json'
            report.write_text(json.dumps({'status': 'publication_pending', 'retainedPreviousManifest': True,
                'errors': {'publication': 'Concurrent valuation writer; previous manifest retained'}}), encoding='utf-8')
            calls, sleeps = [], []
            def run(command):
                calls.append(command)
                return SimpleNamespace(returncode=2)
            self.assertEqual(run_update(['--report', str(report)], run, sleeps.append), 2)
            self.assertEqual(len(calls), 1)
            self.assertEqual(sleeps, [])

    def test_macro_workflow_changes_do_not_launch_duplicate_valuation_runs(self):
        root = Path(__file__).resolve().parents[1]
        macro = (root / '.github/workflows/macro-core-kv.yml').read_text(encoding='utf-8')
        valuation = (root / '.github/workflows/valuation-kv.yml').read_text(encoding='utf-8')
        self.assertIn('scripts/run_valuation_update.py', macro)
        self.assertNotIn('- .github/workflows/macro-core-kv.yml', valuation)


if __name__ == '__main__':
    unittest.main()

"""A failed source must not skip unrelated collections, nor silently turn green."""
from pathlib import Path
import unittest


class WorkflowIsolationTests(unittest.TestCase):
    def test_independent_sources_run_before_failure_is_reported(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/macro-core-kv.yml').read_text(encoding='utf-8')
        for step in ('valuations', 'pig', 'remaining', 'native', 'history', 'funding', 'official'):
            self.assertIn(f'id: {step}\n        continue-on-error: true', workflow)
            self.assertIn(f"steps.{step}.outcome == 'failure'", workflow)
        self.assertNotIn('recover_macro_staging.py', workflow)
        self.assertNotIn('actions/cache/save', workflow)
        self.assertLess(workflow.index('id: native'), workflow.index('id: official'))
        self.assertLess(workflow.index('id: official'), workflow.index('Report collection failures'))
        self.assertIn('exit 1', workflow.split('Report collection failures', 1)[1])

    def test_no_duplicate_valuation_trigger_or_whole_collector_retry(self):
        root = Path(__file__).resolve().parents[1]
        macro = (root / '.github/workflows/macro-core-kv.yml').read_text(encoding='utf-8')
        valuation = (root / '.github/workflows/valuation-kv.yml').read_text(encoding='utf-8')
        collector = (root / 'scripts/collect_valuation.py').read_text(encoding='utf-8')
        self.assertIn('scripts/collect_valuation.py --write-budget', macro)
        self.assertIn('archive.publish_with_conflict_retry(', collector)
        self.assertNotIn('- .github/workflows/macro-core-kv.yml', valuation)


if __name__ == '__main__':
    unittest.main()

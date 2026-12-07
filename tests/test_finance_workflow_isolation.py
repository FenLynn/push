"""A failed source must not skip unrelated collections, nor silently turn green."""
from pathlib import Path
import unittest


class WorkflowIsolationTests(unittest.TestCase):
    def test_independent_sources_run_before_failure_is_reported(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/macro-core-kv.yml').read_text(encoding='utf-8')
        for step in ('valuations', 'pig', 'remaining', 'native', 'history', 'staging', 'official'):
            self.assertIn(f'id: {step}\n        continue-on-error: true', workflow)
            self.assertIn(f"steps.{step}.outcome == 'failure'", workflow)
        self.assertLess(workflow.index('id: native'), workflow.index('id: official'))
        self.assertLess(workflow.index('id: official'), workflow.index('Report collection failures'))
        self.assertIn('exit 1', workflow.split('Report collection failures', 1)[1])


if __name__ == '__main__':
    unittest.main()

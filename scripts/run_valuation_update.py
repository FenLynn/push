"""Bounded CI retry for a safe valuation manifest conflict only.

Restarting the collector reads the newly published manifest and refetches the
same bounded source window. Never retry quotas, access denials, or malformed
sources, and never publish a stale staged manifest over another writer.
"""
import json
import subprocess
import sys
import time
from pathlib import Path


def run_update(arguments, run=None, sleep=None):
    run, sleep = run or subprocess.run, sleep or time.sleep
    arguments = list(arguments)
    report = None
    if '--report' in arguments:
        index = arguments.index('--report')
        if index + 1 < len(arguments):
            report = Path(arguments[index + 1])
    command = [sys.executable, str(Path(__file__).with_name('collect_valuation.py')), *arguments]
    for attempt in range(2):
        # Prevent an old report from qualifying an unrelated new failure.
        if report:
            report.unlink(missing_ok=True)
        result = run(command)
        if result.returncode == 0 or attempt or report is None:
            return result.returncode
        try:
            outcome = json.loads(report.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return result.returncode
        errors = outcome.get('errors')
        if (outcome.get('status') != 'publication_pending'
                or outcome.get('retainedPreviousManifest') is not True
                or not isinstance(errors, dict) or set(errors) != {'publication'}
                or errors['publication'] != 'Concurrent valuation writer; previous manifest retained'):
            return result.returncode
        print('Valuation manifest changed during collection; retrying once after 20 seconds from the latest KV manifest. No stale overwrite.', flush=True)
        sleep(20)
    raise AssertionError('Unreachable valuation retry state')


if __name__ == '__main__':
    raise SystemExit(run_update(sys.argv[1:]))

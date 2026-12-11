from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts.bilibili_schedule import canonical_slot
from scripts.claim_scheduled_job import claim
import sqlite3


class Database:
    enabled = True

    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row

    def query(self, sql, params=None):
        before = self.db.total_changes
        rows = self.db.execute(sql, params or []).fetchall()
        self.db.commit()
        return {'success': True, 'data': [{'results': [dict(row) for row in rows],
                'meta': {'changes': self.db.total_changes - before}}]}

NOW = datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc)


def test_only_original_beijing_slots_and_same_day_repairs_are_allowed():
    assert canonical_slot('2026-12-09T00:23:00Z', NOW) == '2026-12-09T00:23:00.000Z'
    assert canonical_slot('2026-12-09T20:23:00+08:00', NOW) == '2026-12-09T12:23:00.000Z'
    assert canonical_slot('2026-12-09T12:23:15.000Z', NOW) == '2026-12-09T12:23:00.000Z'
    assert canonical_slot('2026-12-09T20:23:59.999+08:00', NOW) == '2026-12-09T12:23:00.000Z'
    for value in ['', '2026-12-08T12:23:00Z', '2026-12-10T00:23:00Z',
                  '2026-12-09T12:24:00Z', '2026-12-09T12:22:59Z', '2026-12-09T12:23:00']:
        with pytest.raises(ValueError):
            canonical_slot(value, NOW)


def test_two_dispatches_cannot_collect_the_same_slot_but_same_run_can_recover():
    client = Database()
    first = canonical_slot('2026-12-09T12:23:00Z', NOW)
    duplicate = canonical_slot('2026-12-09T20:23:15+08:00', NOW)
    assert claim('bilibili', first, client, 'first-run', '2026-12-09')[0]
    assert not claim('bilibili', duplicate, client, 'different-run', '2026-12-09')[0]
    assert claim('bilibili', duplicate, client, 'first-run', '2026-12-09')[0]
    assert not claim('bilibili', duplicate, client, 'first-run', '2026-12-10')[0]


def test_future_timestamp_inside_current_minute_remains_rejected():
    with pytest.raises(ValueError):
        canonical_slot('2026-12-09T12:23:59Z', datetime(2026, 12, 9, 12, 23, 20, tzinfo=timezone.utc))


def test_collect_only_keeps_mac_runner_and_cannot_run_notification_or_drama_jobs():
    text=(Path(__file__).resolve().parents[1]/'.github/workflows/bilibili.yml').read_text(encoding='utf-8')
    assert text.count('inputs.collect_only != true') == 2
    assert 'inputs.audit_only || inputs.drama_baseline_only || inputs.collect_only' in text
    assert 'runs-on: macos-15' in text and 'max-parallel: 2' in text
    assert '\n  schedule:' not in text

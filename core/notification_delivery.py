"""Atomic per-event PushPlus receipts, shared by non-paper notifications."""
from __future__ import annotations

import hashlib
import time
from datetime import datetime, timedelta, timezone

from core.d1_client import D1Client

BJT = timezone(timedelta(hours=8))


def now_bjt():
    return datetime.now(BJT)


def result_rows(result):
    if not result.get('success'):
        raise RuntimeError('Notification ledger is unavailable; sending suppressed')
    return [row for block in result.get('data', []) for row in block.get('results', [])]


class EventLedger:
    def __init__(self, client=None):
        self.client = client or D1Client()
        if not self.client.enabled:
            raise RuntimeError('Notification ledger is not configured; sending suppressed')

    def ensure(self):
        result_rows(self.client.query('''CREATE TABLE IF NOT EXISTS notification_deliveries (
            scope TEXT NOT NULL, event_key TEXT NOT NULL, day TEXT NOT NULL,
            status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            receipt TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
            PRIMARY KEY(scope,event_key)
        )'''))

    def reserve(self, scope, event_key, day):
        result_rows(self.client.query('''INSERT INTO notification_deliveries
            (scope,event_key,day,status,updated_at) VALUES (?,?,?,'pending',?)
            ON CONFLICT(scope,event_key) DO NOTHING''',
            [scope, event_key, day, now_bjt().isoformat()]))

    def state(self, scope, event_key):
        saved = result_rows(self.client.query('''SELECT day,status FROM notification_deliveries
            WHERE scope=? AND event_key=?''', [scope, event_key]))
        if not saved:
            raise RuntimeError('Notification reservation missing')
        return saved[0]

    def claim(self, scope, event_key, day):
        return bool(result_rows(self.client.query('''UPDATE notification_deliveries
            SET status='sending',attempts=attempts+1,updated_at=?
            WHERE scope=? AND event_key=? AND day=? AND status IN ('pending','failed')
            RETURNING event_key''', [now_bjt().isoformat(), scope, event_key, day])))

    def finish(self, scope, event_key, status, receipt=''):
        result_rows(self.client.query('''UPDATE notification_deliveries
            SET status=?,receipt=?,updated_at=? WHERE scope=? AND event_key=?''',
            [status, str(receipt or ''), now_bjt().isoformat(), scope, event_key]))

    def claim_many(self, scope, keys, day):
        claimed = set()
        for offset in range(0, len(keys), 80):
            batch = keys[offset:offset + 80]
            claimed.update(row['event_key'] for row in result_rows(self.client.query('''
                UPDATE notification_deliveries SET status='sending',attempts=attempts+1,updated_at=?
                WHERE scope=? AND day=? AND status IN ('pending','failed') AND event_key IN ('''
                + ','.join('?' for _ in batch) + ') RETURNING event_key',
                [now_bjt().isoformat(), scope, day, *batch])))
        return claimed

    def finish_many(self, scope, keys, status, receipt=''):
        for offset in range(0, len(keys), 80):
            batch = keys[offset:offset + 80]
            result_rows(self.client.query('''UPDATE notification_deliveries
                SET status=?,receipt=?,updated_at=? WHERE scope=? AND event_key IN ('''
                + ','.join('?' for _ in batch) + ')',
                [status, str(receipt or ''), now_bjt().isoformat(), scope, *batch]))


def recipient_scope(channel, name):
    # Different accounts, topics and consumers must not consume each other's events.
    token_hash = hashlib.sha256(str(channel.token).encode()).hexdigest()[:24]
    return f'{name}:{channel.topic}:{token_hash}'


def deliver_event(channel, message, event_key, *, scope, ledger=None, clock=now_bjt, sleep=time.sleep,
                  delivery_day=None):
    """One external message per stable event, retrying explicit failures today only."""
    return deliver_events(channel, [{'key': event_key}], lambda _: message,
                          scope=scope, ledger=ledger, clock=clock, sleep=sleep, delivery_day=delivery_day)


def deliver_events(channel, events, make_message, *, scope, ledger=None, clock=now_bjt, sleep=time.sleep,
                   delivery_day=None):
    """Preserve grouped alerts while atomically claiming each underlying event."""
    ledger = ledger or EventLedger()
    ledger.ensure()
    day = delivery_day or clock().date().isoformat()
    pending = {}
    for event in events:
        event_key = event['key']
        ledger.reserve(scope, event_key, day)
        state = ledger.state(scope, event_key)
        if state['status'] == 'accepted':
            continue
        if state['day'] != day:
            raise RuntimeError('Past-day notification failed; cross-day catch-up is disabled')
        if state['status'] in {'sending', 'unknown'}:
            raise RuntimeError('Notification receipt uncertain; refusing blind resend')
        pending[event_key] = event
    if not pending:
        return True
    for delay in (0, 20, 60, 180, 300):
        if (clock() + timedelta(seconds=delay + 40)).date().isoformat() != day:
            break
        if delay:
            sleep(delay)
        claimed = ledger.claim_many(scope, list(pending), day)
        if not claimed:
            if all(ledger.state(scope, key)['status'] == 'accepted' for key in pending):
                return True
            raise RuntimeError('Notification is reserved by another sender')
        # Another concurrent sender may have claimed a subset; include only ours.
        active = [event for key, event in pending.items() if key in claimed]
        message = make_message(active)
        message.metadata.update(notification_delivery=True, delivery_day=day, disable_split=True)
        message.metadata.pop('pushplus_outcome', None)
        message.metadata.pop('pushplus_receipt', None)
        try:
            sent = channel.send(message)
        except Exception:
            sent = False
            message.metadata['pushplus_outcome'] = 'unknown'
        outcome = 'accepted' if sent else message.metadata.get('pushplus_outcome', 'unknown')
        # After acceptance, retry only the database write, never the HTTP send.
        for write_attempt in range(5):
            try:
                ledger.finish_many(scope, sorted(claimed), outcome, message.metadata.get('pushplus_receipt', ''))
                break
            except RuntimeError:
                if write_attempt == 4:
                    raise
                sleep((1, 3, 10, 30)[write_attempt])
        if sent:
            for key in claimed:
                pending.pop(key, None)
            if not pending or all(ledger.state(scope, key)['status'] == 'accepted' for key in pending):
                return True
            raise RuntimeError('Some notification events are reserved by another sender')
        if outcome != 'failed':
            raise RuntimeError('Notification submission is uncertain; refusing blind retry')
    raise RuntimeError('Notification rejected after same-day retries')

"""Track verified public uploads without notifying baseline or backfilled history."""
from __future__ import annotations

import argparse
import html
import json
import os
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import ContentType, Message
from core.d1_client import D1Client
from core.notification_delivery import EventLedger, deliver_events, now_bjt, recipient_scope, result_rows
from core.runtime_env import load_runtime_env

ROOT = Path(__file__).resolve().parents[1] / 'bilibili'
UID = re.compile(r'[1-9]\d{0,19}\Z')
BV = re.compile(r'BV[0-9A-Za-z]{10}\Z')


def validate_snapshot(data, uid, now):
    timestamp = int(now.timestamp())
    if (not UID.fullmatch(uid) or not isinstance(data, dict)
            or data.get('schemaVersion') != 1 or data.get('uid') != uid
            or data.get('authMode') != 'anonymous' or data.get('source') != 'github-actions-grpc'
            or type(data.get('fetchedAt')) is not int
            or not (timestamp - 7 * 86400) * 1000 <= data['fetchedAt'] <= (timestamp + 300) * 1000
            or not isinstance(data.get('items'), list) or not 1 <= len(data['items']) <= 60):
        raise ValueError('Invalid verified snapshot')
    seen = set()
    for item in data['items']:
        if (not isinstance(item, dict) or item.get('kind') != 'video' or item.get('ownerUid') != uid
                or not isinstance(item.get('id'), str) or not BV.fullmatch(item['id'])
                or item['id'] in seen or not isinstance(item.get('name'), str)
                or not item['name'].strip() or len(item['name']) > 200
                or type(item.get('published')) is not int or not 0 < item['published'] <= timestamp + 300):
            raise ValueError('Invalid verified upload')
        seen.add(item['id'])
    return data


class UploadStore:
    def __init__(self, client=None):
        self.client = client or D1Client()
        if not self.client.enabled:
            raise RuntimeError('Upload ledger is unavailable; sending suppressed')

    def query(self, sql, params=None):
        return result_rows(self.client.query(sql, params))

    def ensure(self):
        self.query('''CREATE TABLE IF NOT EXISTS bilibili_owners (
            uid TEXT PRIMARY KEY, baseline_at INTEGER NOT NULL,
            last_snapshot_at INTEGER NOT NULL DEFAULT 0)''')
        self.query('''CREATE TABLE IF NOT EXISTS bilibili_uploads (
            uid TEXT NOT NULL, bvid TEXT NOT NULL, published INTEGER NOT NULL,
            payload TEXT NOT NULL, first_seen_day TEXT NOT NULL, state TEXT NOT NULL,
            PRIMARY KEY(uid,bvid))''')

    def ingest(self, uid, snapshot, now):
        validate_snapshot(snapshot, uid, now)
        # Store the cutoff before any item writes. A partially failed baseline can
        # resume safely, including historical videos discovered much later.
        cutoff = max(int(now.timestamp()), *(item['published'] for item in snapshot['items']))
        inserted = self.query('''INSERT INTO bilibili_owners (uid,baseline_at) VALUES (?,?)
            ON CONFLICT(uid) DO NOTHING RETURNING uid''', [uid, cutoff])
        owner = self.query('SELECT baseline_at,last_snapshot_at FROM bilibili_owners WHERE uid=?', [uid])[0]
        if snapshot['fetchedAt'] < owner['last_snapshot_at']:
            return False, 0
        observed = 0
        for item in snapshot['items']:
            state = 'baseline' if item['published'] <= owner['baseline_at'] else 'pending'
            payload = json.dumps({**item, 'authorName': str(snapshot.get('authorName') or uid)[:80]}, ensure_ascii=False)
            added = self.query('''INSERT INTO bilibili_uploads
                (uid,bvid,published,payload,first_seen_day,state) VALUES (?,?,?,?,?,?)
                ON CONFLICT(uid,bvid) DO NOTHING RETURNING bvid''',
                [uid, item['id'], item['published'], payload, now.date().isoformat(), state])
            observed += int(bool(added) and state == 'pending')
        self.query('UPDATE bilibili_owners SET last_snapshot_at=MAX(last_snapshot_at,?) WHERE uid=?',
                   [snapshot['fetchedAt'], uid])
        return bool(inserted), observed

    def pending(self, uid, day):
        # Do not turn yesterday's rejected or uncertain receipts into today's news.
        self.query("UPDATE bilibili_uploads SET state='expired' WHERE uid=? AND state='pending' AND first_seen_day<?", [uid, day])
        return self.query("SELECT bvid,payload FROM bilibili_uploads WHERE uid=? AND state='pending' AND first_seen_day=? ORDER BY published,bvid", [uid, day])

    def acknowledge(self, uid, bvid):
        self.query("UPDATE bilibili_uploads SET state='notified' WHERE uid=? AND bvid=? AND state='pending'", [uid, bvid])


def make_message(events):
    items = [event['item'] for event in events]
    author = html.escape(items[0]['authorName'])
    lines = [f'<p>{author} · {len(items)} 条新增投稿</p>']
    for item in items:
        title = html.escape(item['name'])
        lines.append(f'<p><a href="https://www.bilibili.com/video/{item["id"]}">{title}</a></p>')
    return Message(title=f'B站投稿更新 · {items[0]["authorName"]}', content=''.join(lines),
                   type=ContentType.HTML, tags=['bilibili', 'uploads'])


def track_uploads(uids, load_snapshot, store, channel, *, clock=now_bjt, sleep=time.sleep):
    store.ensure()
    ledger = EventLedger(store.client)
    summary = dict(owners=len(uids), baselines=0, newObserved=0, delivered=0, failures=0)
    for uid in uids:
        try:
            snapshot = load_snapshot(uid)
            if snapshot is None:
                summary['failures'] += 1
                continue
            now = clock()
            baseline, observed = store.ingest(uid, snapshot, now)
            summary['baselines'] += int(baseline)
            summary['newObserved'] += observed
            pending = store.pending(uid, now.date().isoformat())
            for offset in range(0, len(pending), 5):
                page = pending[offset:offset + 5]
                events = [{'key': uid + ':' + row['bvid'], 'item': json.loads(row['payload'])} for row in page]
                # Each BV gets its own atomic receipt, even when several share a
                # message. Accepted pages never send again after a later failure.
                deliver_events(channel, events, make_message, scope=recipient_scope(channel, 'bilibili'),
                               ledger=ledger, clock=clock, sleep=sleep, delivery_day=now.date().isoformat())
                for row in page:
                    store.acknowledge(uid, row['bvid'])
                summary['delivered'] += len(page)
        except (RuntimeError, ValueError, OSError, KeyError, IndexError):
            # Never dump transport errors, credentials, or deployment settings.
            summary['failures'] += 1
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--audit-only', action='store_true')
    args = parser.parse_args()
    load_runtime_env()
    try:
        registry = json.loads((ROOT / 'subscriptions.json').read_text(encoding='utf-8'))
        uids = registry.get('uids')
        if registry.get('schemaVersion') != 1 or not isinstance(uids, list) or len(uids) > 50 or any(not isinstance(uid, str) or not UID.fullmatch(uid) for uid in uids):
            raise ValueError('Invalid registry')
        uids = list(dict.fromkeys(uids))
        if not uids:
            print(json.dumps({'owners': 0, 'delivered': 0}))
            return 0
        store = UploadStore()
        if args.audit_only:
            result = []
            for uid in uids:
                owner = store.query('SELECT uid,baseline_at,last_snapshot_at FROM bilibili_owners WHERE uid=?', [uid])
                states = store.query('SELECT state,COUNT(*) AS count FROM bilibili_uploads WHERE uid=? GROUP BY state', [uid])
                result.append({'owner': owner, 'states': states})
            print(json.dumps({'auditOnly': True, 'owners': result}))
            return 0
        from channels.pushplus import PushPlusChannel
        channel = PushPlusChannel(topic=os.getenv('BILIBILI_NOTIFY_TOPIC', 'me'))
        def load(uid):
            path = ROOT / 'data' / (uid + '.json')
            return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
        result = track_uploads(uids, load, store, channel)
        print('BILIBILI_TRACKING=' + json.dumps(result))
        return int(result['failures'] > 0)
    except Exception:
        print('BILIBILI_TRACKING: ledger/configuration unavailable; notification suppressed.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

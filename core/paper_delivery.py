"""Durable, recipient-scoped receipts for paper pages (no sending on import)."""
import hashlib
import json
import time
import os
from pathlib import Path
from datetime import datetime, timedelta, timezone

BJT = timezone(timedelta(hours=8))


def now_bjt():
    return datetime.now(BJT)


def rows(result):
    if not result.get('success'):
        raise RuntimeError('Paper delivery database request failed')
    return [row for block in result.get('data', []) for row in block.get('results', [])]


class PaperDeliveryLedger:
    def __init__(self, client, scope='paper'):
        if not client.enabled:
            raise RuntimeError('Paper delivery requires the configured D1 ledger')
        self.client = client
        self.scope = scope

    def ensure(self):
        rows(self.client.query('''CREATE TABLE IF NOT EXISTS paper_push_pages (
            page_id TEXT PRIMARY KEY, scope TEXT NOT NULL, day TEXT NOT NULL,
            status TEXT NOT NULL, title TEXT NOT NULL, records_json TEXT NOT NULL,
            receipt TEXT DEFAULT '', attempts INTEGER DEFAULT 0,
            updated_at TEXT NOT NULL
        )'''))

    def key(self, key):
        # Preserve the production ledger written by older versions.
        return key if self.scope == 'paper' else f'scope:{self.scope}:{key}'

    def save_records(self, records, pushed_at=None):
        """Idempotent acknowledgements; replaying a receipt never increments counts."""
        stamp = pushed_at or now_bjt().strftime('%Y-%m-%d %H:%M:%S')
        aliases = {}
        for record in records:
            for key in record.get('dedupe_keys') or [record['dedupe_key']]:
                aliases[self.key(key)] = record
        items = list(aliases.items())
        for offset in range(0, len(items), 8):
            chunk = items[offset:offset + 8]
            params = []
            for key, record in chunk:
                params.extend([key, key.split(':', 1)[0], record.get('source_name', ''),
                               record.get('title', ''), record.get('link', ''), record.get('doi', ''),
                               record.get('published_at', ''), record.get('created_at', ''),
                               stamp, stamp, stamp])
            rows(self.client.query('''INSERT INTO paper_push_seen
                (dedupe_key,dedupe_kind,source_name,title,link,doi,published_at,
                 first_seen_created_at,first_pushed_at,last_pushed_at,push_count,updated_at)
                VALUES ''' + ','.join(['(?,?,?,?,?,?,?,?,?,?,1,?)'] * len(chunk)) + '''
                ON CONFLICT(dedupe_key) DO UPDATE SET
                    doi=COALESCE(NULLIF(excluded.doi,''),paper_push_seen.doi),
                    first_pushed_at=MIN(paper_push_seen.first_pushed_at,excluded.first_pushed_at),
                    last_pushed_at=MAX(paper_push_seen.last_pushed_at,excluded.last_pushed_at),
                    updated_at=excluded.updated_at''', params))

    def recover(self):
        # An accepted page is the durable source of truth even if alias writes failed.
        accepted = rows(self.client.query(
            "SELECT page_id,records_json,updated_at FROM paper_push_pages WHERE scope=? AND status='accepted'",
            [self.scope]))
        for page in accepted:
            self.save_records(json.loads(page['records_json']), page['updated_at'])
            self.record(page['page_id'], 'acknowledged')
        # A crash/timeout after submitting cannot safely be retried without a receipt.
        uncertain = rows(self.client.query(
            "SELECT day,records_json FROM paper_push_pages WHERE scope=? AND status IN ('sending','unknown')",
            [self.scope]))
        self.uncertain_today = sum(page['day'] == now_bjt().date().isoformat() for page in uncertain)
        expired = rows(self.client.query('''SELECT day,records_json FROM paper_push_pages
            WHERE scope=? AND day<? AND status IN ('pending','failed')''',
            [self.scope, now_bjt().date().isoformat()]))
        return {key for page in uncertain + expired for record in json.loads(page['records_json'])
                for key in record.get('dedupe_keys') or [record['dedupe_key']]}

    def prepare(self, message, records):
        day = message.metadata['date']
        keys = sorted(record['dedupe_key'] for record in records)
        page_id = hashlib.sha256(json.dumps([self.scope, day, keys], ensure_ascii=False).encode()).hexdigest()
        rows(self.client.query('''INSERT INTO paper_push_pages
            (page_id,scope,day,status,title,records_json,updated_at)
            VALUES (?,?,?,'pending',?,?,?) ON CONFLICT(page_id) DO NOTHING''',
            [page_id, self.scope, day, message.title, json.dumps(records, ensure_ascii=False),
             now_bjt().strftime('%Y-%m-%d %H:%M:%S')]))
        state = rows(self.client.query('SELECT status FROM paper_push_pages WHERE page_id=?', [page_id]))[0]['status']
        return page_id, state

    def claim(self, page_id):
        claimed = rows(self.client.query('''UPDATE paper_push_pages
            SET status='sending',attempts=attempts+1,updated_at=?
            WHERE page_id=? AND status IN ('pending','failed') RETURNING page_id''',
            [now_bjt().strftime('%Y-%m-%d %H:%M:%S'), page_id]))
        return bool(claimed)

    def record(self, page_id, status, receipt=None):
        rows(self.client.query('UPDATE paper_push_pages SET status=?,receipt=COALESCE(?,receipt),updated_at=? WHERE page_id=?',
             [status, None if receipt is None else str(receipt), now_bjt().strftime('%Y-%m-%d %H:%M:%S'), page_id]))

    def journal(self, page_id, status, records, receipt):
        """Keep the HTTP outcome as an artifact even when D1 becomes unavailable."""
        directory = Path(__file__).resolve().parent.parent / 'output/paper/audit'
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f'delivery_{page_id}.json'
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'pageId': page_id, 'scope': self.scope,
            'status': status, 'records': records, 'receipt': receipt,
            'recordedAt': now_bjt().isoformat()}, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temporary, path)
        # The repository is public. Only this redacted summary is uploaded.
        status_path = directory / f'status_{page_id}.json'
        status_path.write_text(json.dumps({'pageId': page_id, 'scope': self.scope,
            'status': status, 'paperCount': len(records),
            'recordedAt': now_bjt().isoformat()}, indent=2), encoding='utf-8')


def deliver_pages(source, engine, source_name, messages, channel_names=None, sleep=time.sleep,
                  clock=now_bjt):
    """Retry explicit failures in this run, never a successful page or yesterday's page."""
    ledger = source._delivery_ledger()
    ledger.ensure()
    completed = 0
    pending = {record['dedupe_key']: record for message in messages
               for record in message.metadata.get('paper_records', [])}
    for index, message in enumerate(messages):
        if index:
            sleep(5)
        records = message.metadata.get('paper_records', [])
        page_id, state = ledger.prepare(message, records)
        if state in {'accepted', 'acknowledged'}:
            ledger.save_records(records)
            ledger.record(page_id, 'acknowledged')
            completed += 1
            for record in records:
                pending.pop(record['dedupe_key'], None)
            continue
        if state in {'sending', 'unknown'}:
            source.logger.error('Paper page has an uncertain receipt; refusing blind resend: %s', page_id)
            continue
        # One daily slot, with bounded same-day recovery inside that slot.
        for delay in (0, 20, 60, 180, 300):
            if delay:
                if (clock() + timedelta(seconds=delay + 40)).date().isoformat() != message.metadata['date']:
                    break
                sleep(delay)
            if clock().date().isoformat() != message.metadata['date']:
                break
            if not ledger.claim(page_id):
                break
            message.metadata.pop('pushplus_receipt', None)
            message.metadata.pop('pushplus_outcome', None)
            try:
                success = engine.run_with_message(message, source_name, channel_names)
            except Exception:
                success = False
                message.metadata['pushplus_outcome'] = 'unknown'
            outcome = 'accepted' if success else message.metadata.get('pushplus_outcome', 'failed')
            try:
                ledger.journal(page_id, outcome, records, message.metadata.get('pushplus_receipt', ''))
            except OSError:
                source.logger.warning('Could not write local paper receipt artifact; persisting to D1')
            # Persist the page receipt before proceeding or retrying anything else.
            for attempt in range(5):
                try:
                    ledger.record(page_id, outcome, message.metadata.get('pushplus_receipt', ''))
                    if success:
                        ledger.save_records(records)
                        ledger.record(page_id, 'acknowledged', message.metadata.get('pushplus_receipt', ''))
                    break
                except RuntimeError:
                    if attempt == 4:
                        raise
                    sleep((1, 3, 10, 30)[attempt])
            if success:
                completed += 1
                for record in records:
                    pending.pop(record['dedupe_key'], None)
                source.logger.info('Paper page acknowledged: %s (%s papers)', message.title, len(records))
                break
            if outcome == 'unknown':
                source.logger.error('Paper send timed out without a receipt; refusing blind retry: %s', page_id)
                break
            source.logger.warning('Paper page rejected; retrying this page today: %s', message.title)
    source._pending_seen_records = list(pending.values())
    source._run_audit.update(acknowledgedPages=completed, totalPages=len(messages))
    source._write_run_audit()
    if getattr(source, '_uncertain_today', 0):
        raise RuntimeError('Paper pages have unresolved submission receipts today; manual verification required')
    return completed

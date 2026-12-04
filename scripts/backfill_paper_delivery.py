#!/usr/bin/env python3
"""Backfill verified historical page receipts. Dry-run unless --apply is given."""
import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core.d1_client import D1Client
from core.paper_delivery import PaperDeliveryLedger, now_bjt, rows


def validate(pages):
    if not isinstance(pages, list) or not pages:
        raise ValueError('Expected a nonempty list of verified page receipts')
    seen = set()
    for page in pages:
        identity = (int(page['runId']), int(page['page']))
        if identity in seen:
            raise ValueError('Repeated run/page in manifest')
        seen.add(identity)
        if not re.fullmatch(r'[a-f0-9]{40}', page['sha']):
            raise ValueError('Missing historical commit SHA')
        if page.get('verification') not in {'exact_replay', 'retained_subset_all_pages_accepted'}:
            raise ValueError('Missing successful-page replay evidence')
        if page['day'] != page['acceptedAt'][:10] or page['day'] >= now_bjt().date().isoformat():
            raise ValueError('Backfill is only for verified, past-day receipts')
        for record in page['records']:
            if not record.get('title') or not record.get('source_name'):
                raise ValueError('Incomplete historical paper identity')
            for key in record.get('dedupe_keys') or [record['dedupe_key']]:
                if not re.fullmatch(r'(doi|title|link|fallback):[a-f0-9]{64}', key):
                    raise ValueError('Invalid dedupe alias')
    return pages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    pages = validate(json.loads(args.manifest.read_text(encoding='utf-8')))
    print(json.dumps({'apply': args.apply, 'verifiedPages': len(pages),
                      'uniquePapers': len({record['dedupe_key'] for page in pages for record in page['records']})}))
    if not args.apply:
        return
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    client = D1Client()
    original_query = client.query

    def retry_query(sql, params=None):
        # All writes below are idempotent; an interrupted backfill is resumable.
        for delay in (0, 1, 3, 10, 30):
            if delay:
                time.sleep(delay)
            result = original_query(sql, params)
            if result.get('success'):
                return result
        return result

    client.query = retry_query
    ledger = PaperDeliveryLedger(client)
    ledger.ensure()
    backup = ROOT / 'output/paper/audit' / ('before_backfill_' + now_bjt().strftime('%Y%m%d_%H%M%S'))
    backup.mkdir(parents=True, exist_ok=False)
    for table in ['paper_push_seen', 'paper_push_pages']:
        (backup / (table + '.json')).write_text(json.dumps(rows(client.query('SELECT * FROM ' + table)),
            ensure_ascii=False, indent=2), encoding='utf-8')
    for page in sorted(pages, key=lambda page: page['acceptedAt']):
        ledger.save_records(page['records'], page['acceptedAt'])
        page_id = f"history:{page['runId']}:{page['page']}"
        rows(client.query('''INSERT INTO paper_push_pages
            (page_id,scope,day,status,title,records_json,receipt,attempts,updated_at)
            VALUES (?,'paper',?,'acknowledged',?,?,?,1,?) ON CONFLICT(page_id) DO NOTHING''',
            [page_id, page['day'], page['title'], json.dumps(page['records'], ensure_ascii=False),
             f"github:{page['runId']}/page:{page['page']}", page['acceptedAt']]))
    all_keys = sorted({ledger.key(key) for page in pages for record in page['records']
                       for key in record['dedupe_keys']})
    for offset in range(0, len(all_keys), 80):
        keys = all_keys[offset:offset + 80]
        saved = rows(client.query('SELECT dedupe_key FROM paper_push_seen WHERE dedupe_key IN (' +
                                 ','.join('?' for _ in keys) + ')', keys))
        if len(saved) != len(keys):
            raise RuntimeError('Backfill verification failed')
    print(json.dumps({'verifiedPagesBackfilled': len(pages), 'backupDirectory': str(backup)}))


if __name__ == '__main__':
    main()

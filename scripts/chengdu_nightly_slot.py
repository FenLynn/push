"""Completed evening slots in KV, under estate-core-kv-single-writer.

This is a completion receipt, not a KV lock/CAS. History still uses immutable
content fingerprints. A stale/missing receipt may repeat a read, never a new day.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
CST = dt.timezone(dt.timedelta(hours=8))
PREFIX = 'estate:chengdu:nightly:v1:'
CRONS = {'17 13 * * *': 21, '17 15 * * *': 23}


def resolve_slot(event, requested='', cron='', now=None):
    now = (now or dt.datetime.now(CST)).astimezone(CST)
    if event == 'schedule':
        if cron not in CRONS:
            raise ValueError('Unknown Chengdu nightly schedule')
        hour = CRONS[cron]
        start = now.replace(hour=hour, minute=17, second=0, microsecond=0)
        if start > now:
            start -= dt.timedelta(days=1)
        requested = start.strftime('%Y-%m-%d/') + str(hour)
    elif requested and event != 'workflow_dispatch':
        raise ValueError('Nightly slot requires schedule or manual dispatch')
    elif not requested:
        return ''
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}/(?:21|23)', requested):
        raise ValueError('Invalid nightly slot')
    day, hour = requested.split('/')
    start = dt.datetime.combine(dt.date.fromisoformat(day), dt.time(int(hour), 17), CST)
    # Never replay yesterday after a reboot/long queue: the public source rolls.
    end = min(start + dt.timedelta(minutes=90), start.replace(hour=23, minute=59, second=0))
    if not start <= now <= end:
        raise ValueError('Nightly slot outside same-day collection window; no backdated query')
    return requested


def read_receipts(kv, slot):
    if not kv.enabled:
        raise RuntimeError('KV credentials required for nightly receipts')
    result = kv.get(PREFIX + slot[:7])
    if not result.get('success'):
        if result.get('error') == 'not found':
            return {'version': 1, 'slots': {}}
        raise RuntimeError('Cannot read nightly KV receipts; refusing blind duplicate')
    value = json.loads(result['value'])
    if value.get('version') != 1 or not isinstance(value.get('slots'), dict):
        raise ValueError('Invalid nightly KV receipts')
    return value


def needs_collection(kv, slot):
    receipt = read_receipts(kv, slot)['slots'].get(slot)
    if receipt is None:
        return True
    if not isinstance(receipt, dict) or receipt.get('sourceDate') != slot[:10] or not receipt.get('runId'):
        raise ValueError('Invalid completion receipt; refusing silent skip')
    return False


def complete(kv, slot, audit, run_id, now=None):
    # Called only after exact published-audit -> KV readback succeeds.
    from scripts.verify_chengdu_relay import published_observations
    records, date = published_observations(audit)
    if date != slot[:10]:
        raise ValueError('Official source date is not the requested evening date; slot remains incomplete')
    if not re.fullmatch(r'\d+', str(run_id)):
        raise ValueError('GitHub run ID required for completion evidence')
    receipts = read_receipts(kv, slot)
    if slot in receipts['slots']:
        if not needs_collection(kv, slot):
            return False
    receipts['slots'][slot] = {'sourceDate': date, 'runId': str(run_id),
        'quality': records[0]['quality'] if records else 'official',
        'verifiedAt': (now or dt.datetime.now(dt.timezone.utc)).isoformat(timespec='seconds')}
    result = kv.put(PREFIX + slot[:7], json.dumps(receipts, separators=(',', ':')))
    if not result.get('success'):
        raise RuntimeError('Nightly completion receipt write failed')
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--complete', metavar='AUDIT')
    args = parser.parse_args()
    slot = resolve_slot(os.getenv('GITHUB_EVENT_NAME', ''), os.getenv('CHENGDU_NIGHTLY_SLOT', ''),
                        os.getenv('CHENGDU_SCHEDULE', ''))
    if not slot:
        needed = True  # Ordinary manual diagnostics and national-source calls unchanged.
    else:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        kv = CloudflareKVClient(timeout_seconds=30, direct=True)
        if args.complete:
            complete(kv, slot, json.loads(Path(args.complete).read_text(encoding='utf-8')),
                     os.environ['GITHUB_RUN_ID'])
            print(json.dumps({'slot': slot, 'completed': True}))
            return
        needed = needs_collection(kv, slot)
    if args.complete:
        return
    target = os.getenv('GITHUB_OUTPUT')
    if target:
        with open(target, 'a', encoding='utf-8') as stream:
            stream.write('needed=' + str(needed).lower() + '\n')
    print(json.dumps({'slot': slot or None, 'collectionNeeded': needed}))


if __name__ == '__main__':
    main()

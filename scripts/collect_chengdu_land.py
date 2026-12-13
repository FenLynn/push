"""Actions-only public collector. Compact yearly evidence; bounded KV writes."""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.chengdu_land import LandClient, aggregate, monthly_release, encode_ledger, decode_ledger, hash_data, GROUP, SCHEMA
from core.estate_core_sources import EstateKVArchive
from core.macro_core_kv import MemoryKV, packed


class LandArchive(EstateKVArchive):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.land_pending, self.land_refs = {}, {}

    def stage_ledger(self, year, ledger):
        envelope = json.loads(encode_ledger(ledger))
        key = f'estate:chengdu-land:v1:{year}:{envelope["sha256"]}'
        ref = {'key': key, 'hash': envelope['sha256'], 'notices': len(ledger['notices']), 'schema': SCHEMA}
        if self.original.get('landLedgers', {}).get(str(year)) != ref:
            self.land_pending[key] = envelope
            self.pending[key] = envelope
        self.land_refs[str(year)] = ref
        self.manifest.setdefault('landLedgers', {})[str(year)] = ref

    def _rebase(self, current):
        if current.get('landLedgers', {}) != self.original.get('landLedgers', {}):
            raise RuntimeError('Land ledger changed concurrently; rerun the serialized collector')
        super()._rebase(current)
        self.pending.update(self.land_pending)
        self.manifest.setdefault('landLedgers', {}).update(self.land_refs)


def load_notices(archive):
    notices = {}
    for year, ref in archive.original.get('landLedgers', {}).items():
        value = archive.request('get', ref['key'])
        if not value.get('success'): raise RuntimeError('Land evidence missing; refusing partial overwrite')
        ledger = decode_ledger(value['value'])
        if ledger.get('schema') != SCHEMA or ledger.get('year') != year:
            raise ValueError('Land ledger identity mismatch')
        notices.update(ledger['notices'])
    return notices


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--history', action='store_true')
    parser.add_argument('--incremental-only', action='store_true', help='Daily job: wait for verified initial history')
    parser.add_argument('--from-year', type=int, default=2013)
    parser.add_argument('--to-year', type=int, default=dt.date.today().year)
    parser.add_argument('--output')
    parser.add_argument('--max-new-keys', type=int, default=240)
    args = parser.parse_args()
    if not 2013 <= args.from_year <= args.to_year <= dt.date.today().year:
        parser.error('Official requested range must be within 2013..current year')
    if not 1 <= args.max_new_keys <= 300:
        parser.error('KV write budget must be 1..300 keys')
    if args.dry_run:
        kv = MemoryKV()
    else:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        kv = CloudflareKVClient(timeout_seconds=30, direct=True)
    archive, client = LandArchive(kv), LandClient()
    notices = load_notices(archive)
    if args.incremental_only and not notices:
        print(json.dumps({'skipped': True, 'reason': 'land history not initialized; no source requests or KV writes'}))
        return
    # Daily discovery only walks the current and previous year; history is explicit.
    start = args.from_year if args.history or not notices else dt.date.today().year - 1
    entries = list(client.discover(start, args.to_year))
    if not entries: raise RuntimeError('No public land result index entries')
    cutoff = (dt.date.today() - dt.timedelta(days=45)).isoformat()
    todo = [e for e in entries if args.history or e['id'] not in notices or e['published'] >= cutoff]
    legacy = None
    if args.history and any(e['published'] < '2018-01-01' for e in todo):
        legacy = client.legacy_plans(args.to_year)
        print(json.dumps({'legacyPlanCodes': len(legacy.plans), 'amendments': len(legacy.changes),
                          'unreadablePlans': len(legacy.unreadable)}), flush=True)
    for i, notice in enumerate(client.collect(todo, legacy), 1):
        if notice.get('error') and notice['id'] in notices and not notices[notice['id']].get('error'):
            # A transport outage must not erase a previously verified result.
            print(json.dumps({'retainedNotice': notice['id'], 'error': notice['error']}), flush=True)
            continue
        notices[notice['id']] = notice
        if i % 50 == 0: print(f'land: {i}/{len(todo)} public result notices parsed', flush=True)
    months, audit = aggregate(notices)
    errors = [{'id': n['id'], 'date': n['published'], 'error': n['error']} for n in notices.values() if n.get('error')]
    unresolved = [r for n in notices.values() for r in n['rows'] if r['status'] == 'unresolved']
    years = sorted({n['published'][:4] for n in notices.values()})
    for year in years:
        ledger = {'schema': SCHEMA, 'year': year,
            'notices': {id: n for id, n in notices.items() if n['published'].startswith(year)}}
        archive.stage_ledger(year, ledger)
    for month, categories in sorted(months.items()):
        # Fingerprint only this month's verified parcels; later months must not
        # rewrite all old monthly observations or create duplicate snapshots.
        archive.ingest(monthly_release(month, categories, hash_data(categories)))
    if not months: raise RuntimeError('No completely verified residential month; no price/zero substitution')
    archive.source_status(GROUP)
    if audit['blockedMonths']:
        archive.manifest['sources'][GROUP]['status'] = 'partial'
    archive.manifest['sources'][GROUP]['coverage'] = {'first': min(months), 'last': max(months),
        'verifiedMonths': len(months), 'excludedMonths': audit['blockedMonths'], 'noticeErrors': len(errors),
        'unresolvedParcels': len(unresolved), 'scope': '已核验官方公告样本；不是房屋库存或土地财政收入'}
    # One manifest + touched evidence/year shards + changed monthly source proofs.
    changed_shards = sum(hash_data(shard) != archive.original.get('parts', {}).get(part, {}).get('hash') for part, shard in archive.shards.items())
    new_keys = 1 + len(archive.pending) + changed_shards
    if new_keys > args.max_new_keys:
        raise RuntimeError(f'KV write budget exceeded ({new_keys}>{args.max_new_keys}); narrow explicit backfill years')
    result = archive.publish()
    report = {**result, 'dryRun': args.dry_run, 'officialRequests': client.requests,
        'discovered': len(entries), 'rechecked': len(todo), 'notices': len(notices),
        'firstVerifiedMonth': min(months), 'lastVerifiedMonth': max(months), 'verifiedMonths': len(months),
        'writeBudgetUpperBound': new_keys, 'compressedEvidenceBytes': sum(len(packed(v).encode()) for v in archive.land_pending.values()),
        'audit': audit, 'errors': errors, 'unresolved': unresolved}
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps({'report': report, 'manifest': archive.manifest,
            'shards': archive.shards}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ('errors', 'unresolved')}, ensure_ascii=False), flush=True)
    if not args.dry_run:
        # Verify the exact published monthly observations, not a fresh source fetch.
        readback = LandArchive(kv)
        for meta in archive.manifest['series']:
            if meta['group'] != GROUP: continue
            for part, ref in archive.manifest['parts'].items():
                if ref['group'] != GROUP: continue
                expected = archive.shard(GROUP, ref['year'])['series'].get(meta['id'], {}).get('points', {})
                actual = readback.shard(GROUP, ref['year'])['series'].get(meta['id'], {}).get('points', {})
                if any(actual.get(d, {}).get('value') != p['value'] for d, p in expected.items()):
                    raise RuntimeError('Land KV readback mismatch')
        print(json.dumps({'verified': True, 'storage': 'kv', 'group': GROUP}))


if __name__ == '__main__': main()

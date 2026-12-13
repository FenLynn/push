"""Recover verified, unreferenced immutable releases after a writer conflict.

Dry run by default. No new source fetch, no invented data, no database. Existing
manifest documents are never replayed backwards to an old source revision.
"""
import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.macro_core_kv import MacroKVArchive, digest


def verify_staged(key, doc, group):
    if not isinstance(doc, dict) or doc.get('group') != group:
        return False
    if doc.get('schema') not in ('market-observations-v1', 'verified-history-bundle-v1') or urlparse(doc.get('url', '')).hostname != 'www.stats.gov.cn':
        raise ValueError('Staged release source/schema not accepted')
    fingerprint = digest({k: doc.get(k) for k in ('group', 'url', 'publishedAt', 'publishedDate', 'text', 'records', 'schema')})
    if fingerprint != doc.get('hash') or not key.endswith(':' + fingerprint):
        raise ValueError(f'Staged release hash mismatch: {key} ({fingerprint}, stored {doc.get("hash")})')
    if doc['schema'] == 'verified-history-bundle-v1':
        # These are owned by backfill_macro_history's source checkpoints.
        # Never replay an orphan bundle as an individual official publication.
        return False
    return True


def ingest_staged(archive, key, doc):
    """Reuse the exact immutable source object and its original collection time."""
    archive.ingest(doc)
    doc_id = key.split(':')[4]
    ref = archive.manifest['documents'][doc_id]
    if ref['key'] != key:
        raise ValueError('Staged version identity changed; manual review required')
    archive.pending.pop(key, None)  # Already exists; never rewrite its provenance.
    ref['firstSeenAt'] = doc['firstSeenAt']
    for shard in archive.shards.values():
        for series in shard['series'].values():
            for point in series['points'].values():
                if point.get('releaseKey') == key:
                    point['collectedAt'] = doc['collectedAt']
                    point['firstSeenAt'] = doc['firstSeenAt']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--group', choices=['materialprices', 'householdincome', 'capacity', 'coreprices', 'pmistructure'], required=True)
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--report', help='Generated recovery status JSON without credentials')
    args = parser.parse_args()
    from dotenv import load_dotenv
    from core.kv_client import CloudflareKVClient
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    kv = CloudflareKVClient(timeout_seconds=30, direct=True)
    if getattr(kv,'finance_remote',False):
        raise RuntimeError('V1 staging replay disabled: single finance archive is authoritative')
    archive = MacroKVArchive(kv)
    base = f'{kv.API_BASE}/accounts/{kv.account_id}/storage/kv/namespaces/{kv.namespace_id}'
    headers = {'Authorization': f'Bearer {kv.api_token}'}
    candidates, cursor = [], ''
    for _ in range(10):
        response = kv.transport.get(base + '/keys', headers=headers,
            params={'prefix': archive.prefix + ':release:', 'limit': 1000, 'cursor': cursor}, timeout=30)
        response.raise_for_status(); payload = response.json()
        if not payload.get('success'):
            raise RuntimeError('KV staged-key listing failed')
        candidates += [r['name'] for r in payload['result']
            if r['name'].split(':')[4] not in archive.original['documents']]
        cursor = payload.get('result_info', {}).get('cursor')
        if not cursor:
            break
    else:
        raise RuntimeError('Staging listing exceeds explicit recovery bound')
    selected = {}
    for offset in range(0, len(candidates), 10):
        response = kv.transport.post(base + '/bulk/get', headers=headers,
            json={'keys': candidates[offset:offset + 10], 'type': 'text'}, timeout=30)
        response.raise_for_status(); payload = response.json()
        if not payload.get('success'):
            raise RuntimeError('KV staged-release read failed')
        for key, raw in payload['result']['values'].items():
            # Bulk JSON parsing can canonicalize 100.0 to 100 on the API side;
            # verify the original stored representation, not reserialized JS.
            doc = json.loads(raw) if isinstance(raw, str) else None
            if verify_staged(key, doc, args.group):
                # Among orphan versions of a never-published document, recover
                # the last one actually staged, not arbitrary key-list order.
                prior = selected.get(doc['url'])
                if not prior or doc['collectedAt'] > prior[1]['collectedAt']:
                    selected[doc['url']] = (key, doc)
    for key, doc in sorted(selected.values(), key=lambda r: r[1].get('publishedDate') or ''):
        ingest_staged(archive, key, doc)
    report = {'mode': 'publish' if args.publish else 'dry-run', 'group': args.group,
        'verifiedReleases': len(selected), 'observations': archive.changed, 'status': 'verified'}
    def write_report():
        print(json.dumps(report, ensure_ascii=False), flush=True)
        if args.report:
            Path(args.report).parent.mkdir(parents=True, exist_ok=True)
            Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    if args.publish and selected:
        archive.source_status(args.group)
        try:
            report.update(archive.publish()); report['status'] = 'published'
        except RuntimeError as exc:
            report['status'] = 'waiting_for_quota' if 'free usage limit' in str(exc).lower() else 'retained'
            report['error'] = str(exc)
            write_report()
            raise
    write_report()


if __name__ == '__main__':
    main()

"""Refresh existing Push optics snapshot tags without fetching papers or using AI."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.d1_client import D1Client
from core.kv_client import CloudflareKVClient
from core.paper_labels import PaperLabelStore, refresh_snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, default=Path('output/paper/optics_snapshot.json'))
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    key = os.getenv('OPTICS_SNAPSHOT_KV_KEY', 'dashboard:snapshot:optics:latest')
    kv = CloudflareKVClient()
    if args.snapshot.is_file():
        snapshot = json.loads(args.snapshot.read_text(encoding='utf-8'))
    elif args.publish and kv.enabled:
        response = kv.get(key)
        if not response.get('success'):
            raise RuntimeError('Existing optics snapshot could not be read; no replacement published')
        snapshot = json.loads(response['value'])
    else:
        raise RuntimeError('No existing optics snapshot; run RSS ingestion first')
    if not isinstance(snapshot.get('items'), list):
        raise RuntimeError('Invalid optics snapshot; no replacement published')
    # Legacy snapshots have no evidence fingerprint. Wait for a normal ingestion
    # rebuild rather than guessing which version of an article a grade belongs to.
    if any('reviewFingerprint' not in item for item in snapshot['items']):
        raise RuntimeError('Snapshot predates ABC metadata; rebuild through RSS ingestion first')
    labels, availability = PaperLabelStore(D1Client().query).labels([item['id'] for item in snapshot['items']])
    if availability != 'available':
        raise RuntimeError('ABC tag store unavailable; leave the existing snapshot untouched')
    refreshed = refresh_snapshot(snapshot, labels, availability)
    args.snapshot.parent.mkdir(parents=True, exist_ok=True)
    args.snapshot.write_text(json.dumps(refreshed, ensure_ascii=False, indent=2), encoding='utf-8')
    published = False
    if args.publish and kv.enabled:
        published = bool(kv.put(key, json.dumps(refreshed, ensure_ascii=False, separators=(',', ':'))).get('success'))
        if not published:
            raise RuntimeError('Refreshed ABC snapshot was not published; local copy retained')
    print(json.dumps({'scope': 'push_abc_labels', 'items': len(refreshed['items']),
                      'tags': refreshed['meta']['abcLabels'], 'published': published,
                      'apiAttempts': 0}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (RuntimeError, ValueError) as error:
        print(json.dumps({'status': 'STOPPED', 'reason': str(error)}, ensure_ascii=False))
        raise SystemExit(2)

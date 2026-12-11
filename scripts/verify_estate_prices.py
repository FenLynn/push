"""Read back the exact published price history from KV; no source re-fetch."""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.estate_core_sources import EstateKVArchive

PRICE_GROUPS = {'realestate', 'estate_chengdu_price', 'estate_xian_price'}


def price_points(shards):
    result = {}
    for shard in shards.values():
        if shard['group'] not in PRICE_GROUPS:
            continue
        for sid, series in shard.get('series', {}).items():
            result.setdefault(sid, {}).update(series.get('points', {}))
    return result


def verify_prices(kv, bundle, waits=(10, 20, 40)):
    if bundle.get('report', {}).get('sources', {}).get('prices', {}).get('status') != 'ok':
        raise ValueError('Cannot certify an incomplete price collection')
    expected = price_points(bundle['shards'])
    if not expected:
        raise ValueError('Expected price observations missing')
    for attempt in range(len(waits) + 1):
        try:
            archive = EstateKVArchive(kv)
            for ref in archive.original['parts'].values():
                if ref['group'] in PRICE_GROUPS:
                    archive.shard(ref['group'], ref['year'])
            actual = price_points(archive.shards)
            coverage = []
            for sid, points in expected.items():
                for date, point in points.items():
                    stored = actual.get(sid, {}).get(date)
                    if not stored or any(stored.get(key) != point.get(key) for key in ('value', 'quality', 'sourceUrl', 'schema')):
                        raise ValueError(f'Price KV readback mismatch: {sid}/{date}')
                dates = sorted(actual[sid])
                coverage.append({'id': sid, 'first': dates[0], 'last': dates[-1], 'count': len(dates)})
            return coverage
        except (ValueError, RuntimeError):
            if attempt == len(waits):
                raise
            time.sleep(waits[attempt])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--expected-audit', required=True)
    args = parser.parse_args()
    from dotenv import load_dotenv
    from core.kv_client import CloudflareKVClient
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    bundle = json.loads(Path(args.expected_audit).read_text(encoding='utf-8'))
    coverage = verify_prices(CloudflareKVClient(timeout_seconds=30, direct=True), bundle)
    print(json.dumps({'verified': True, 'storage': 'kv', 'coverage': coverage}, ensure_ascii=False))


if __name__ == '__main__': main()

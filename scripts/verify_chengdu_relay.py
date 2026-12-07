"""Live relay acceptance; read-only by default and after the existing KV writer."""
import argparse
import datetime as dt
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import requests
from core.chengdu_public import CST, PUBLIC_PAGE, chengdu_relay_config, fetch_chengdu, parse_chengdu


def verify_relay(session):
    config = chengdu_relay_config()
    if config is None:
        raise ValueError('Relay configuration is required for the end-to-end test')
    base, secret = config
    for method, path, authenticated, expected in [
            ('GET', '/chengdu/time', False, 403),
            ('POST', '/chengdu/transactions', False, 403),
            ('GET', '/chengdu/transactions', True, 405),
            ('POST', '/chengdu/time', True, 405),
            ('GET', '/chengdu/not-allowlisted', True, 404)]:
        response = session.request(method, base + path,
            headers={'X-Crawler-Secret': secret} if authenticated else {},
            timeout=(8, 15), allow_redirects=False)
        if response.status_code != expected:
            raise ValueError(f'Relay guard failed: {method} {path}, expected {expected}, got {response.status_code}')
    records, date = parse_chengdu(fetch_chengdu(session))
    if not 0 <= (dt.datetime.now(CST).date() - dt.date.fromisoformat(date)).days <= 2:
        raise ValueError('Relay returned stale/future official observations')
    return records, date


def verify_kv(kv, records, date):
    from core.estate_core_sources import EstateKVArchive
    last_error = None
    for attempt in range(3):
        try:
            archive = EstateKVArchive(kv)
            points = archive.shard('estate_chengdu_transactions', int(date[:4]))['series']
            for record in records:
                sid = 'estate.kvcore.estate_chengdu_transactions.' + record['metric']
                series = points.get(sid, {})
                point = series.get('points', {}).get(date)
                if not point or point.get('value') != record['value'] or point.get('quality') != 'official':
                    raise ValueError('KV official observation missing/mismatched: ' + record['metric'])
                if (point.get('sourceUrl') != PUBLIC_PAGE or point.get('date') != date
                        or series.get('unit') != record['unit'] or series.get('frequency') != 'daily'):
                    raise ValueError('KV provenance/date mismatch: ' + record['metric'])
            channel = archive.original.get('sources', {}).get('estate_chengdu_transactions', {}).get('channels', {}).get('official', {})
            if channel.get('status') != 'ok' or channel.get('transport') != 'vps_relay':
                raise ValueError('KV does not confirm a successful VPS relay publication')
            return
        except (ValueError, RuntimeError) as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(10)  # Bounded propagation wait, not a source/write retry.
    raise last_error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check-kv', action='store_true', help='Read back existing KV; never writes')
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    session = requests.Session()
    session.trust_env = False
    session.headers['User-Agent'] = 'Mozilla/5.0'
    records, date = verify_relay(session)
    if args.check_kv:
        from core.kv_client import CloudflareKVClient
        verify_kv(CloudflareKVClient(timeout_seconds=30, direct=True), records, date)
    print(json.dumps({'ok': True, 'transport': 'vps_relay', 'scope': '全市住宅',
                      'sourceDate': date, 'sourceUrl': PUBLIC_PAGE, 'kvReadback': args.check_kv,
                      'values': {r['metric']: r['value'] for r in records}}, ensure_ascii=False))


if __name__ == '__main__':
    main()

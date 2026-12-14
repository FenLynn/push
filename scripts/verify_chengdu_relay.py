"""Live relay acceptance; read-only by default and after the existing KV writer."""
import argparse
import datetime as dt
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import requests
from core.chengdu_public import BACKUP_PAGE, CST, PUBLIC_PAGE, chengdu_relay_config, fetch_chengdu, parse_chengdu, parse_chengdu_regions


def verify_guards(session):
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


def verify_relay(session):
    verify_guards(session)
    records, date = parse_chengdu(fetch_chengdu(session))
    if not 0 <= (dt.datetime.now(CST).date() - dt.date.fromisoformat(date)).days <= 2:
        raise ValueError('Relay returned stale/future official observations')
    return records, date


def published_observations(bundle):
    """Compare the exact writer snapshot, not a later live/intraday request."""
    report = bundle.get('report') or {}
    source = (report.get('sources') or {}).get('chengdu') or {}
    channel = (source.get('channels') or {}).get('official') or {}
    expected = report.get('expectedDate')
    backup = bool(expected and (channel.get('status') != 'ok' or channel.get('date') != expected))
    if (report.get('storage') != 'kv' or report.get('dryRun') is not False
            or source.get('error') or not source.get('releases')
            or channel.get('transport') != 'vps_relay'):
        raise ValueError('Acceptance requires a successful real VPS-to-KV publication audit')
    if backup:
        channel = source['channels'].get('public_backup') or {}
    if channel.get('status') != 'ok' or (expected and channel.get('date') != expected):
        raise ValueError('No verified observation for the requested date')
    date = dt.date.fromisoformat(channel.get('date') or '').isoformat()
    if backup:
        cutoff = dt.datetime.fromisoformat(channel.get('observedAt') or '')
        if not cutoff.tzinfo or cutoff.astimezone(CST).date().isoformat() != date:
            raise ValueError('Backup date does not match its published cutoff')
    quality, url = ('secondary', BACKUP_PAGE) if backup else ('official', PUBLIC_PAGE)
    shard = (bundle.get('shards') or {}).get('estate_chengdu_transactions:' + date[:4]) or {}
    series = shard.get('series') or {}
    fields = {'region_type': '全市', 'dated': date}
    for field, metric, unit in [('spf_countnum', 'newhome_count', '套'),
                                 ('clf_countnum', 'secondhand_count', '套'),
                                 ('spf_area', 'newhome_area', '平方米'),
                                 ('clf_area', 'secondhand_area', '平方米')]:
        row = series.get('estate.kvcore.estate_chengdu_transactions.' + metric) or {}
        point = (row.get('points') or {}).get(date) or {}
        if (point.get('quality') != quality or point.get('sourceUrl') != url
                or (backup and (point.get('observedAt') != channel['observedAt'] or point.get('observationStatus') != 'intraday'))
                or point.get('date') != date or row.get('unit') != unit or row.get('frequency') != 'daily'):
            raise ValueError('Published audit scope/date/provenance mismatch: ' + metric)
        fields[field] = point.get('value')
    records, date = parse_chengdu([fields], expected_date=date)
    if backup:
        for record in records:
            record.update(quality='secondary', observedAt=channel['observedAt'], observationStatus='intraday')
    elif (source.get('channels') or {}).get('regions', {}).get('status') == 'ok':
        region_rows = [fields]
        for name, prefix in [('中心城区', 'central_'), ('郊区新城', 'suburban_')]:
            item = {'region_type': name, 'dated': date}
            for field, metric, unit in [('spf_countnum', 'newhome_count', '套'), ('clf_countnum', 'secondhand_count', '套'),
                                       ('spf_area', 'newhome_area', '平方米'), ('clf_area', 'secondhand_area', '平方米')]:
                meta = series.get('estate.kvcore.estate_chengdu_transactions.' + prefix + metric) or {}
                point = meta.get('points', {}).get(date) or {}
                if (meta.get('unit') != unit or meta.get('frequency') != 'daily' or point.get('quality') != 'official'
                        or point.get('sourceUrl') != PUBLIC_PAGE or point.get('date') != date):
                    raise ValueError('Published regional scope/date/provenance mismatch: ' + prefix + metric)
                item[field] = point.get('value')
            region_rows.append(item)
        records.extend(parse_chengdu_regions(region_rows))
    return records, date


def verify_kv(kv, records, date):
    from core.estate_core_sources import EstateKVArchive
    backup = bool(records and records[0].get('quality') == 'secondary')
    quality, url = ('secondary', BACKUP_PAGE) if backup else ('official', PUBLIC_PAGE)
    last_error = None
    propagation_waits = (10, 20, 40)
    for attempt in range(len(propagation_waits) + 1):
        try:
            archive = EstateKVArchive(kv)
            points = archive.shard('estate_chengdu_transactions', int(date[:4]))['series']
            for record in records:
                sid = 'estate.kvcore.estate_chengdu_transactions.' + record['metric']
                series = points.get(sid, {})
                point = series.get('points', {}).get(date)
                if (not point or point.get('value') != record['value'] or point.get('quality') != quality
                        or (backup and (point.get('observedAt') != record['observedAt'] or point.get('observationStatus') != 'intraday'))):
                    raise ValueError('KV observation missing/mismatched: ' + record['metric'])
                if (point.get('sourceUrl') != url or point.get('date') != date
                        or series.get('unit') != record['unit'] or series.get('frequency') != 'daily'):
                    raise ValueError('KV provenance/date mismatch: ' + record['metric'])
            channels = archive.original.get('sources', {}).get('estate_chengdu_transactions', {}).get('channels', {})
            if backup:
                channel = channels.get('public_backup', {})
                if channel.get('status') != 'ok' or channel.get('date') != date or channel.get('observedAt') != records[0]['observedAt']:
                    raise ValueError('KV public backup cutoff mismatch')
                return
            channel = channels.get('official', {})
            if channel.get('status') != 'ok' or channel.get('transport') != 'vps_relay':
                raise ValueError('KV does not confirm a successful VPS relay publication')
            return
        except (ValueError, RuntimeError) as exc:
            last_error = exc
            if attempt < len(propagation_waits):
                # Freshly published immutable shard/manifest can be hidden by an
                # older KV edge view for about a minute. Keep exact comparisons;
                # this is bounded read propagation, never a source/write retry.
                print(json.dumps({'kvReadback': 'waiting-for-propagation',
                                  'attempt': attempt + 1, 'waitSeconds': propagation_waits[attempt]}), flush=True)
                time.sleep(propagation_waits[attempt])
    raise last_error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--guards-only', action='store_true')
    parser.add_argument('--check-kv', action='store_true', help='Read back existing KV; never writes')
    parser.add_argument('--expected-audit', help='Exact public-data audit written by this workflow collector')
    args = parser.parse_args()
    if args.expected_audit and not args.check_kv:
        parser.error('--expected-audit requires --check-kv')
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    session = requests.Session()
    session.trust_env = False
    session.headers['User-Agent'] = 'Mozilla/5.0'
    if args.guards_only:
        if args.expected_audit or args.check_kv:
            parser.error('Relay guard check is not publication acceptance')
        verify_guards(session)
        return
    if args.expected_audit:
        if chengdu_relay_config() is None:
            raise ValueError('Relay configuration is required for the end-to-end test')
        records, date = published_observations(json.loads(Path(args.expected_audit).read_text(encoding='utf-8')))
    else:
        records, date = verify_relay(session)
    if args.check_kv:
        from core.kv_client import CloudflareKVClient
        verify_kv(CloudflareKVClient(timeout_seconds=30, direct=True), records, date)
    backup = records[0].get('quality') == 'secondary'
    print(json.dumps({'ok': True, 'transport': 'public_backup' if backup else 'vps_relay', 'scope': '全市住宅',
                      'sourceDate': date, 'sourceUrl': BACKUP_PAGE if backup else PUBLIC_PAGE, 'kvReadback': args.check_kv,
                      'verificationBasis': 'published_audit' if args.expected_audit else 'live_source',
                      'values': {r['metric']: r['value'] for r in records}}, ensure_ascii=False))


if __name__ == '__main__':
    main()

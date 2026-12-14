"""Small native-frequency recovery writer, exclusively immutable KV.

Full source histories seed a series once; later runs retain all old shards and
only revisit published recent observations, never prune or forward-fill.
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.macro_core_kv import MacroKVArchive, MemoryKV, packed
from core.market_native_recovery import MarketNativeClient, SOURCES, SCHEMA


def ingest_native(archive, release, backfill=False):
    if (release.get('schema') != SCHEMA or urlparse(release['url']).hostname not in MarketNativeClient.hosts
            or not release.get('records') or len(packed(release).encode()) > 16 * 1024 * 1024):
        raise ValueError('Native release source/schema/size contract changed')
    latest = {r['metric']: r for r in archive.original['series'] if r['group'] == release['group']}
    records = release['records']
    if not backfill:
        records = [r for r in records if not latest.get(r['metric'], {}).get('latest')
                   or r['date'] >= (dt.date.fromisoformat(latest[r['metric']]['latest']['date'])
                       - dt.timedelta(days=400 if r['frequency'] == 'monthly' else 90)).isoformat()]
    if records:
        archive.ingest({**release, 'records': records})


def repair_closes(archive, client, date):
    """Repair just two original unadjusted close series, in one publication."""
    date = dt.date.fromisoformat(date).isoformat()
    for code, group, metric, label in (
            ('000001.SS', 'margin', 'sh_close', '上证指数'),
            ('000300.SS', 'marketreview', 'csi300_close', '沪深300指数')):
        data, rows, url = client.index_close(code, metric, label+'收盘')
        selected = [row for row in rows if row['date'] == date]
        if len(selected) != 1:
            raise ValueError('Missing or ambiguous original daily close: '+code+' '+date)
        release = client.source_release(group, url, data, selected, '腾讯公开'+label+'原始day日线（非复权字段）')
        ingest_native(archive, release, backfill=True)
    return archive.publish()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', choices=['all', *SOURCES], default='all')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--backfill', action='store_true')
    parser.add_argument('--report')
    parser.add_argument('--close-date', help='Recheck one published CN trading day, without running other sources')
    args = parser.parse_args()
    if args.dry_run:
        kv = MemoryKV()
    else:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        kv = CloudflareKVClient(timeout_seconds=30, direct=True)
    archive = MacroKVArchive(kv)
    client = MarketNativeClient(archive=archive, incremental=not args.backfill)
    if args.close_date:
        if args.backfill or args.source != 'all':
            parser.error('Choose only a close date')
        print(json.dumps(repair_closes(archive, client, args.close_date)))
        return 0
    client.existing_commodity_rollup = any(r['id'] == 'finance.kvcore.commodity.close_monthly_archive' for r in archive.original['series'])
    report = {'mode': 'dry-run' if args.dry_run else 'kv-only', 'sources': {}}
    for source in SOURCES if args.source == 'all' else [args.source]:
        if source=='marketpe' and hasattr(archive.kv,'book'):
            continue  # Monthly PE and SH close already have canonical owners.
        try:
            count = 0
            for release in client.collect(source):
                ingest_native(archive, release, args.backfill)
                count += 1
            if not count:
                raise ValueError('No accepted native source')
            archive.source_status(source)
            report['sources'][source] = {'status': 'ok', 'releases': count}
        except Exception as exc:
            archive.source_status(source, exc)
            report['sources'][source] = {'status': 'retained', 'error': str(exc)[:200]}
        print(json.dumps({source: report['sources'][source]}, ensure_ascii=False), flush=True)
    try:
        report.update(archive.publish())
        report['publication'] = 'validated' if args.dry_run else 'published'
    except RuntimeError as exc:
        report.update(publication='retained', error=str(exc))
    report['coverage'] = [{k: r.get(k) for k in ('id', 'frequency', 'unit', 'count', 'firstDate')}
                           | {'lastDate': r.get('latest', {}).get('date')}
                           for r in archive.manifest['series'] if r['group'] in {*SOURCES, 'pig'}]
    if args.report:
        path = Path(args.report); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return int(report['publication'] == 'retained' or any(s['status'] != 'ok' for s in report['sources'].values()))


if __name__ == '__main__':
    raise SystemExit(main())

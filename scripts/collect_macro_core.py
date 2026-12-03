"""Official macro -> KV only. Dry-run never loads credentials or touches D1."""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.macro_core_kv import MacroKVArchive, MemoryKV
from core.macro_core_sources import OfficialMacroClient
from core.market_observation_sources import MarketObservationClient, GROUPS as OBSERVATION_GROUPS


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--limit', type=int, default=8, help='Maximum official articles checked per source')
    parser.add_argument('--pages', type=int, default=3, help='NBS listing pages; increase explicitly for backfill (max 120)')
    parser.add_argument('--since', default='1960-01-01', help='Earliest requested observation; never interpolate missing dates')
    parser.add_argument('--report', help='Write generated coverage audit JSON (no credentials)')
    parser.add_argument('--backfill', action='store_true', help='Recheck full source history instead of the recent revision window')
    parser.add_argument('--source', choices=['all', 'observations', 'nbs', 'policyfunds', 'creditstructure', 'industryprofit', 'fxflows', *OBSERVATION_GROUPS], default='all')
    args = parser.parse_args()
    args.since = dt.date.fromisoformat(args.since).isoformat()
    if args.dry_run:
        kv = MemoryKV()
    else:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        kv = CloudflareKVClient(timeout_seconds=30, direct=True)
    archive, public = MacroKVArchive(kv), OfficialMacroClient()
    market = MarketObservationClient(pages=max(1, min(120, args.pages)), since=args.since)
    report = {'mode': 'dry-run' if args.dry_run else 'kv-only', 'sources': {}}
    sources = (['policyfunds', 'creditstructure', 'industryprofit', 'fxflows', *OBSERVATION_GROUPS] if args.source == 'all'
               else OBSERVATION_GROUPS if args.source == 'observations'
               else OBSERVATION_GROUPS[:5] if args.source == 'nbs' else [args.source])
    for source in sources:
        count = 0
        try:
            client = market if source in OBSERVATION_GROUPS else public
            for release in client.collect(source, max(1, min(1000, args.limit))):
                release['records'] = [r for r in release['records'] if r['date'] >= args.since]
                if source in OBSERVATION_GROUPS and not args.backfill:
                    # Initial collection keeps all available history. Routine
                    # runs version only a bounded recent window; a changed XLS
                    # checksum must not duplicate decades into every release.
                    existing = {r['metric']: r for r in archive.original['series'] if r['group'] == source}
                    release['records'] = [r for r in release['records'] if not existing.get(r['metric'], {}).get('latest')
                        or r['date'] >= (dt.date.fromisoformat(existing[r['metric']]['latest']['date']) -
                            dt.timedelta(days=400 if r['frequency'] in ('monthly', 'quarterly') else 90)).isoformat()]
                if not release['records']:
                    continue
                archive.ingest(release)
                count += 1
            if not count:
                raise ValueError('No accepted official releases')
            archive.source_status(source)
            report['sources'][source] = {'status': 'ok', 'releasesChecked': count}
        except Exception as exc:
            archive.source_status(source, exc)
            report['sources'][source] = {'status': 'retained', 'releasesChecked': count, 'error': str(exc)[:180]}
        print(json.dumps({'source': source, **report['sources'][source]}, ensure_ascii=False), file=sys.stderr, flush=True)
    report['historyErrors'] = market.history_errors
    if archive.changed or archive.original['series']:
        report.update(archive.publish())
        report['latest'] = {group: max((s['latest']['date'] for s in archive.manifest['series'] if s['group'] == group and s.get('latest')), default=None) for group in sources}
        report['coverage'] = [{k: s.get(k) for k in ('id', 'label', 'unit', 'frequency', 'count')} | {
            'latest': s.get('latest', {}).get('date'),
            'first': min((d for shard in archive.shards.values() for sid, r in shard['series'].items() if sid == s['id'] for d in r['points']), default=None)
        } for s in archive.manifest['series'] if s['group'] in sources]
    else:
        report['status'] = 'no_valid_data_no_publication'
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)
    if any(result['status'] != 'ok' for result in report['sources'].values()):
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Official macro -> KV only. Dry-run never loads credentials or touches D1."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.macro_core_kv import MacroKVArchive, MemoryKV
from core.macro_core_sources import OfficialMacroClient


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--limit', type=int, default=8, help='Bounded recent release recheck per source (max 20)')
    parser.add_argument('--source', choices=['all', 'policyfunds', 'creditstructure', 'industryprofit', 'fxflows'], default='all')
    args = parser.parse_args()
    if args.dry_run:
        kv = MemoryKV()
    else:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        kv = CloudflareKVClient(timeout_seconds=30, direct=True)
    archive, public = MacroKVArchive(kv), OfficialMacroClient()
    report = {'mode': 'dry-run' if args.dry_run else 'kv-only', 'sources': {}}
    sources = ['policyfunds', 'creditstructure', 'industryprofit', 'fxflows'] if args.source == 'all' else [args.source]
    for source in sources:
        count = 0
        try:
            for release in public.collect(source, args.limit):
                archive.ingest(release)
                count += 1
            if not count:
                raise ValueError('No accepted official releases')
            archive.source_status(source)
            report['sources'][source] = {'status': 'ok', 'releasesChecked': count}
        except Exception as exc:
            archive.source_status(source, exc)
            report['sources'][source] = {'status': 'retained', 'releasesChecked': count, 'error': str(exc)[:180]}
    if archive.changed or archive.original['series']:
        report.update(archive.publish())
        report['latest'] = {group: max((s['latest']['date'] for s in archive.manifest['series'] if s['group'] == group and s.get('latest')), default=None) for group in sources}
    else:
        report['status'] = 'no_valid_data_no_publication'
    print(json.dumps(report, ensure_ascii=False), flush=True)
    if any(result['status'] != 'ok' for result in report['sources'].values()):
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

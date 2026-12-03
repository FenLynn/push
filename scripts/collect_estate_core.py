"""Official estate -> KV, including bounded first-run history. Never imports D1."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.macro_core_kv import MemoryKV
from core.estate_core_sources import EstateKVArchive, EstateClient, parse_prices, parse_activity


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--history', action='store_true')
    parser.add_argument('--source', choices=['all', 'nbs', 'land', 'credit', 'chengdu'], default='all')
    parser.add_argument('--output', help='Local public-data audit bundle, no credentials')
    parser.add_argument('--verified-index', help='Previously verified audit bundle: re-fetch missing NBS URLs, never import its values')
    args = parser.parse_args()
    if args.dry_run:
        kv = MemoryKV()
    else:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        kv = CloudflareKVClient(timeout_seconds=30, direct=True)
    archive, client = EstateKVArchive(kv), EstateClient()
    report = {'storage': 'kv', 'dryRun': args.dry_run, 'sources': {}}
    sources = ['nbs', 'land', 'credit', 'chengdu'] if args.source == 'all' else [args.source]
    status_groups = {'nbs': ['realestate', 'estate_chengdu_price', 'estate_xian_price', 'estate_sales', 'estate_supply', 'estate_funding'],
                     'land': ['estate_land'], 'credit': ['estate_credit'], 'chengdu': ['estate_chengdu_transactions']}
    for source in sources:
        count, error = 0, None
        history = args.history or not any(s['group'] in status_groups[source] for s in archive.original['series'])
        try:
            releases = client.collect(source, history)
            if args.verified_index and source == 'nbs':
                index = json.loads(Path(args.verified_index).read_text(encoding='utf-8'))['manifest']['documents']
                present = {d['url'] for d in archive.original['documents'].values() if d['group'] in ('realestate', 'estate_sales')}
                urls = {d['url']: d['group'] for d in index.values() if d['group'] in ('realestate', 'estate_sales') and d['url'] not in present}
                def backfill():
                    for url, group in sorted(urls.items()):
                        if not url.startswith('https://www.stats.gov.cn/sj/zxfb/'):
                            raise ValueError('Unverified historical source URL')
                        yield from (parse_prices if group == 'realestate' else parse_activity)(client.get(url), url)
                releases = backfill()
            for release in releases:
                archive.ingest(release)
                count += 1
                if count % 12 == 0:
                    print(f'{source}: {count} releases verified', file=sys.stderr, flush=True)
            if not count and not (args.verified_index and source == 'nbs'):
                raise ValueError('No accepted official releases')
        except Exception as exc:
            error = str(exc)[:180]
        for group in status_groups[source]:
            archive.source_status(group, error)
        report['sources'][source] = {'releases': count, 'status': 'retained' if error else 'ok', 'error': error}
        print(json.dumps({source: report['sources'][source]}, ensure_ascii=False), flush=True)
    # Publish source health even on first-run empty sources; no empty successful observations.
    report.update(archive.publish())
    report['coverage'] = []
    for meta in archive.manifest['series']:
        points = []
        for ref in archive.manifest['parts'].values():
            if ref['group'] == meta['group']:
                points.extend(archive.shard(ref['group'], ref['year'])['series'].get(meta['id'], {}).get('points', {}).values())
        dates = sorted(p['date'] for p in points)
        report['coverage'].append({'id': meta['id'], 'count': len(dates), 'first': dates[0] if dates else None, 'last': dates[-1] if dates else None})
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps({'report': report, 'manifest': archive.manifest,
            'shards': archive.shards}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)
    # A documented inaccessible city source does not invalidate national observations.
    return int(any(v['status'] != 'ok' for k, v in report['sources'].items() if k != 'chengdu'))


if __name__ == '__main__':
    raise SystemExit(main())

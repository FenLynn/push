"""Official estate -> KV, including bounded first-run history. Never imports D1."""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.macro_core_kv import MemoryKV
from core.estate_core_sources import EstateKVArchive, EstateClient, parse_prices, parse_activity

STATUS_GROUPS = {'nbs': ['realestate', 'estate_chengdu_price', 'estate_xian_price', 'estate_sales', 'estate_supply', 'estate_funding'],
                 'prices': ['realestate', 'estate_chengdu_price', 'estate_xian_price'],
                 'land': ['estate_land'], 'credit': ['estate_credit'], 'chengdu': ['estate_chengdu_transactions']}


def collection_exit_code(report, manifest):
    """A preserved snapshot is an explicit degraded result, not an ingestion outage."""
    available = {row['group'] for row in manifest['series'] if row.get('latest')}
    return int(any(info['error'] and (source in ('chengdu', 'prices') or any(group not in available for group in STATUS_GROUPS[source]))
                   for source, info in report['sources'].items()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--history', action='store_true')
    parser.add_argument('--source', choices=['all', 'nbs', 'prices', 'land', 'credit', 'chengdu'], default='all')
    parser.add_argument('--skip-chengdu', action='store_true',
                        help='Shared national-source workflow: leave Chengdu to its two evening checks')
    parser.add_argument('--output', help='Local public-data audit bundle, no credentials')
    parser.add_argument('--verified-index', help='Previously verified audit bundle: re-fetch missing NBS URLs, never import its values')
    args = parser.parse_args()
    recovery = os.getenv('CHENGDU_RECOVERY_DATE', '').strip()
    if recovery and (args.source != 'chengdu' or args.history or os.getenv('CHENGDU_NIGHTLY_SLOT')):
        parser.error('Date-specific recovery requires a standalone Chengdu run')
    if args.skip_chengdu and args.source != 'all':
        parser.error('--skip-chengdu is only valid with --source all')
    if args.dry_run:
        kv = MemoryKV()
    else:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        kv = CloudflareKVClient(timeout_seconds=30, direct=True)
    archive, client = EstateKVArchive(kv), EstateClient()
    client.recovery_date = recovery or None
    report = {'storage': 'kv', 'dryRun': args.dry_run, 'sources': {}}
    if recovery or os.getenv('CHENGDU_NIGHTLY_SLOT'):
        report['expectedDate'] = recovery or os.environ['CHENGDU_NIGHTLY_SLOT'][:10]
    sources = ['nbs', 'land', 'credit', 'chengdu'] if args.source == 'all' else [args.source]
    if args.skip_chengdu:
        sources.remove('chengdu')
    status_groups = STATUS_GROUPS
    for source in sources:
        count, error, channels = 0, None, None
        history = args.history or not any(s['group'] in status_groups[source] for s in archive.original['series'])
        try:
            releases = client.collect(source, history)
            price_batch = []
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
                if source == 'prices':
                    price_batch.append(release)
                    if len(price_batch) == 12:
                        archive.ingest_price_batch(price_batch)
                        price_batch = []
                else:
                    archive.ingest(release)
                count += 1
                if count % 12 == 0:
                    print(f'{source}: {count} releases verified', file=sys.stderr, flush=True)
            if price_batch:
                archive.ingest_price_batch(price_batch)
            if not count and not (args.verified_index and source == 'nbs'):
                raise ValueError('No accepted official releases')
        except Exception as exc:
            error = (type(exc).__name__ + ': ' + str(exc)[-145:])[:180]
            channels = getattr(exc, 'channels', None)
        for group in status_groups[source]:
            archive.source_status(group, error)
        report['sources'][source] = {'releases': count, 'status': 'retained' if error else 'ok', 'error': error}
        if isinstance(client.history_errors, dict) and client.history_errors.get(source):
            report['sources'][source]['historyErrors'] = client.history_errors[source]
        if source == 'chengdu' and channels:
            archive.manifest['sources']['estate_chengdu_transactions']['channels'] = channels
            report['sources'][source]['channels'] = channels
        if source == 'chengdu' and not error:
            state = archive.manifest['sources']['estate_chengdu_transactions']
            state['channels'] = client.chengdu_channels
            state['status'] = 'fallback' if client.chengdu_channels.get('public_backup', {}).get('status') == 'ok' else 'ok'
            report['sources'][source].update(status=state['status'], channels=state['channels'])
        print(json.dumps({source: report['sources'][source]}, ensure_ascii=False), flush=True)
        if error and os.getenv('GITHUB_ACTIONS') == 'true':
            print(f'::warning title=Estate source retained::{source}: {error}')
    # A failed one-off lookup must not change even the current source health.
    if recovery and report['sources']['chengdu']['error']:
        return 1
    # Publish source health even on first-run empty sources; no empty successful observations.
    report.update(archive.publish())
    report['degraded'] = any(info['error'] for info in report['sources'].values())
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
    # Healthy KV publication with retained source data is not a failed pipeline.
    # Both Chengdu channels failing must alert, even with an older snapshot.
    return collection_exit_code(report, archive.manifest)


if __name__ == '__main__':
    raise SystemExit(main())

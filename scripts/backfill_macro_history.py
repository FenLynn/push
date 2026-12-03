"""Bounded, resumable public-source backfill; storage is exclusively KV.

Accepted source releases are cached as public JSON between workflow runs. A
daily KV quota failure cannot lose the gathered history or publish half a
manifest. This program never imports the legacy Finance/D1 collector.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.macro_core_kv import MacroKVArchive, MemoryKV, digest, packed
from core.pig_history_source import parse_pig_history

ORDER = ['pig', 'shibor', 'bond', 'crossborder', 'forex', 'sugar', 'industryprofit', 'materialprices', 'coreprices', 'pmistructure',
         'householdincome', 'capacity', 'creditstructure', 'policyfunds']
SCAN_SCHEMA = 'macro-history-20261204-v1'
SCHEMAS = {'pig': ('hog-weekly-history-v1', 'hqb.nxin.com'),
           'creditstructure': ('official-credit-ytd-v2', 'www.pbc.gov.cn'),
           'policyfunds': ('official-macro-v1', 'www.pbc.gov.cn'),
           'industryprofit': ('official-macro-v1', 'www.stats.gov.cn')}
SCHEMAS.update({g: ('market-observations-v1', 'www.stats.gov.cn')
                for g in ['materialprices', 'coreprices', 'pmistructure', 'householdincome', 'capacity']})
SCHEMAS.update({g: ('native-market-history-v1', host) for g, host in [
    ('shibor', 'datacenter-web.eastmoney.com'), ('bond', 'datacenter.eastmoney.com'),
    ('crossborder', 'datacenter.eastmoney.com'), ('forex', 'www.safe.gov.cn'), ('sugar', 'www.msweet.com.cn')]})


def validate_release(value):
    group = value.get('group')
    if group not in SCHEMAS:
        raise ValueError('Unsupported cached source group')
    schema, host = SCHEMAS[group]
    if value.get('schema') != schema or urlparse(value.get('url', '')).hostname != host:
        raise ValueError('Cached source/schema is not accepted')
    if group == 'creditstructure' and value.get('basis') != 'year-to-date':
        raise ValueError('Credit cumulative basis not proven')
    if group == 'pig':
        parsed = parse_pig_history(json.loads(value['text']), value['url'])
        if parsed['records'] != value['records']:
            raise ValueError('Cached hog records do not match raw source')
    if not value.get('records'):
        raise ValueError('Empty cached release')
    if any(r.get('sourceUrl') and urlparse(r['sourceUrl']).hostname != host for r in value['records']):
        raise ValueError('Unexpected per-observation source host')
    return value


def fingerprint(release):
    return digest({k: release.get(k) for k in ('group', 'url', 'publishedAt', 'publishedDate', 'text', 'records', 'schema')})


def bundle_releases(group, releases, part='all'):
    """Package verified seed publications, not a reconstruction of old vintages.

    Exact source bodies remain inside the immutable bundle, and every point
    keeps its original article URL/publication date. No arithmetic is used.
    """
    points = {}
    for release in releases:
        for raw in release['records']:
            record = {**raw, 'sourceUrl': raw.get('sourceUrl') or release['url'], 'sourceSchema': release['schema'],
                      'sourceName': release['source'], 'publishedAt': release.get('publishedAt'),
                      'publishedDate': release.get('publishedDate')}
            identity = (raw['metric'], raw['date'])
            prior = points.get(identity)
            published = record.get('publishedAt') or record.get('publishedDate') or ''
            previous = (prior.get('publishedAt') or prior.get('publishedDate') or '') if prior else ''
            if prior and published == previous and prior['value'] != record['value']:
                raise ValueError('Conflicting source values with no ordered publication revision')
            if prior is None or published >= previous:
                points[identity] = record
    listing = releases[0]['url'].split('#')[0]
    bundle = {'group': group, 'url': listing + '#dashboard-verified-history-bundle-v1-' + group + '-' + part,
              'source': '核验历史首见批次（逐点保留原始来源）', 'schema': 'verified-history-bundle-v1',
              'text': '本系统首次导入的来源快照，不代表当年首次发布版本；原始正文见 origins。SHA256=' + digest(releases),
              'publishedAt': None, 'publishedDate': None, 'origins': releases,
              'records': sorted(points.values(), key=lambda r: (r['date'], r['metric']))}
    if len(packed(bundle).encode()) > 16 * 1024 * 1024:
        raise ValueError('Historical group bundle exceeds safe KV size; split it explicitly, never truncate')
    return bundle


def yearly_bundles(group, releases):
    # Native daily histories can have tens of thousands of observations. Keep
    # both immutable bodies and resulting KV values comfortably bounded while
    # retaining all observations, instead of clipping a large source response.
    years = defaultdict(list)
    for source in releases:
        parts = defaultdict(list)
        for record in source['records']:
            parts[record['date'][:4]].append(record)
        for year, records in parts.items():
            years[year].append({**source, 'records': records,
                'historySubset': {'year': year, 'originalFingerprint': fingerprint(source)}})
    return [bundle_releases(group, sources, year) for year, sources in sorted(years.items())]


def replay(archive, releases, limit):
    pending, rejected = [], []
    for release in releases:
        try:
            validate_release(release)
        except ValueError as exc:
            rejected.append({'url': release.get('url'), 'error': str(exc)})
            continue
        doc_id = digest({'url': release['url']})[:24]
        if (archive.original.get('documents', {}).get(doc_id, {}).get('hash') == fingerprint(release)
                or archive.original.get('historyImports', {}).get(doc_id) == fingerprint(release)):
            continue
        pending.append(release)
    pending.sort(key=lambda r: (ORDER.index(r['group']), r.get('publishedAt') or r.get('publishedDate') or '', r['url']))
    selected = pending[:limit]
    groups = defaultdict(list)
    for release in selected:
        groups[release['group']].append(release)
    for group, publications in groups.items():
        for bundle in yearly_bundles(group, publications):
            archive.ingest(bundle)
    for release in selected:
        archive.manifest.setdefault('historyImports', {})[digest({'url': release['url']})[:24]] = fingerprint(release)
    return {'acceptedThisRun': len(selected), 'remainingReleases': len(pending) - len(selected),
            'rejected': rejected, 'coverage': [{'id': sid, 'count': len(row['points'])}
                for shard in archive.shards.values() for sid, row in shard['series'].items()]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage-dir', default='artifacts/macro-history-staging')
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--scan', action='store_true', help='Scan official histories when the cached scan is absent')
    parser.add_argument('--rescan', action='store_true')
    parser.add_argument('--budget', type=int, default=2000, help='Maximum verified source publications per run, packaged by group')
    parser.add_argument('--report', default='artifacts/macro-history-resume.json')
    args = parser.parse_args()
    folder = Path(args.stage_dir); folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / 'scan-state.json'
    state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
    if state.get('schema') != SCAN_SCHEMA:
        state = {'schema': SCAN_SCHEMA}
    if args.scan:
        scans = [('pig', 1), ('native', 1), ('nbs', 120), ('creditstructure', 40), ('policyfunds', 80)]
        for source, pages in scans:
            if state.get(source) and not args.rescan:
                continue
            report_path = folder / ('scan-' + source + '.json')
            command = [sys.executable, 'scripts/collect_macro_core.py', '--dry-run', '--source', source,
                       '--pages', str(pages), '--limit', '1000', '--backfill', '--stage-dir', str(folder), '--report', str(report_path)]
            result = subprocess.run(command, stdout=subprocess.DEVNULL)
            checked = json.loads(report_path.read_text(encoding='utf-8')) if report_path.exists() else {}
            messages = [r.get('error', '') for errors in checked.get('historyErrors', {}).values() for r in errors]
            transient = any(any(token in message for token in ['security interstitial', 'HTTP transport', 'HTTP 429',
                'HTTP 500', 'HTTP 502', 'HTTP 503', 'HTTP 504']) for message in messages)
            state[source] = result.returncode == 0 and not transient
            state_path.write_text(json.dumps(state, sort_keys=True), encoding='utf-8')
    if args.publish:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        kv = CloudflareKVClient(timeout_seconds=30, direct=True)
    else:
        kv = MemoryKV()
    archive = MacroKVArchive(kv)
    releases = [json.loads(path.read_text(encoding='utf-8'))
                for group in ORDER for path in (folder / group).glob('*.json')]
    report = replay(archive, releases, max(1, min(5000, args.budget)))
    report.update(mode='publish' if args.publish else 'dry-run', scans=state)
    if report['acceptedThisRun']:
        try:
            report.update(archive.publish()); report['status'] = 'published' if args.publish else 'validated'
        except RuntimeError as exc:
            report.update(status='waiting_for_quota' if 'free usage limit' in str(exc).lower() else 'retained', error=str(exc))
    else:
        report['status'] = 'up_to_date'
    report['plannedImmutableObjects'] = len(archive.pending)
    report['coverage'] = [{k: row.get(k) for k in ('id', 'group', 'metric', 'unit', 'frequency', 'firstDate', 'count')}
                          | {'lastDate': row.get('latest', {}).get('date')} for row in archive.manifest['series']]
    target = Path(args.report); target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ('coverage', 'rejected')}, ensure_ascii=False), flush=True)
    return int(report['status'] in ('waiting_for_quota', 'retained'))


if __name__ == '__main__':
    raise SystemExit(main())

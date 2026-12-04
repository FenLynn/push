"""Targeted, idempotent recovery of verified native FX and one OMO release.

No SQL/legacy finance imports, estimation or cached credentials in reports.
Use the common serialized KV writer; explicit publication is required.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.macro_core_kv import MacroKVArchive, MemoryKV
from core.macro_core_sources import OfficialMacroClient, parse_omo
from core.long_market_history import LongMarketHistoryClient

OMO_SEED = 'https://www.pbc.gov.cn/zhengcehuobisi/125207/125213/125431/125475/4765048/index.html'
OMO_DATE = '2023-01-12'
OMO_METRICS = ('repo_7d_amount', 'repo_7d_rate', 'repo_14d_amount', 'repo_14d_rate')
FX_STARTS = {'usd': '1994-01-01', 'jpy': '1994-01-01', 'eur': '2002-04-02', 'gbp': '2006-08-01'}


def repair(archive, official=None, native=None):
    metadata = {r['id']: r for r in archive.original['series']}
    missing_fx = [metric for metric, first in FX_STARTS.items()
                  if (metadata.get('finance.kvcore.forex.' + metric, {}).get('firstDate') or '9999') > first]
    imported = []
    if missing_fx:
        for release in (native or LongMarketHistoryClient()).collect('forex'):
            for metric, first in FX_STARTS.items():
                records = [r for r in release['records'] if r['metric'] == metric]
                if (not records or min(r['date'] for r in records) > first
                        or any(r['frequency'] != 'daily' for r in records)):
                    raise ValueError('Native forex history incomplete; previous archive retained')
            archive.ingest(release)
        archive.source_status('forex')
        imported.append('forex')
    # Inspect the actual date, not just a firstDate summary or a document marker.
    shard = archive.shard('policyfunds', '2023')
    missing_omo = [metric for metric in OMO_METRICS
                   if OMO_DATE not in shard['series'].get('finance.kvcore.policyfunds.' + metric, {}).get('points', {})]
    if missing_omo:
        client = official or OfficialMacroClient()
        release = parse_omo(client.get(OMO_SEED), OMO_SEED)
        if ({r['date'] for r in release['records']} != {OMO_DATE}
                or {r['metric'] for r in release['records']} != set(OMO_METRICS)):
            raise ValueError('Official OMO seed contract changed; no synthetic replacement')
        archive.ingest(release)
        imported.append('policyfunds:2023-01-12')
    return imported


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--report')
    args = parser.parse_args()
    if args.publish:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        kv = CloudflareKVClient(timeout_seconds=30, direct=True)
    else:
        kv = MemoryKV()
    archive = MacroKVArchive(kv)
    report = {'mode': 'publish' if args.publish else 'dry-run', 'storage': 'kv'}
    try:
        imported = repair(archive)
        report['imported'] = imported
        if imported:
            report.update(archive.publish())
            report['status'] = 'published' if args.publish else 'validated'
        else:
            report['status'] = 'up_to_date'
        report['coverage'] = [{k: r.get(k) for k in ('id', 'frequency', 'count', 'firstDate')}
                              | {'lastDate': r.get('latest', {}).get('date')}
                              for r in archive.manifest['series']
                              if r['group'] == 'forex' or r['id'].split('.')[-1] in OMO_METRICS]
    except (ValueError, RuntimeError) as exc:
        report.update(status='retained', error=str(exc))
    if args.report:
        path = Path(args.report); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return int(report['status'] == 'retained')


if __name__ == '__main__':
    raise SystemExit(main())

"""Read-only, per-series native PB/yield audit. No KV writes or interpolation."""
import argparse
import concurrent.futures
import datetime as dt
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.valuation_sources import ValuationClient, EM

METRICS = {'pb', 'dividend_yield', 'yield_total', 'yield_calculation'}


def industry_gap_values(payload, meta):
    # The original endpoint uses this explicit no-data contract for a period
    # with no observations (e.g. sports after 2025), not a zero-valued series.
    if payload.get('code') == 9201 and payload.get('result') is None and payload.get('message') == '返回数据为空':
        return {}
    result = payload.get('result') or {}; rows = result.get('data') or []
    if not payload.get('success') or len(rows) != result.get('count'):
        raise ValueError('Original industry gap query incomplete')
    if any(row['BOARD_CODE'] != meta['code'] or row['BOARD_NAME'] != meta['objectLabel'] for row in rows):
        raise ValueError('Original industry identity mismatch')
    return {row['TRADE_DATE'][:10]: row['PB_MRQ'] for row in rows}


def analyse_points(meta, points, sessions):
    dates = [row['date'] for row in points]
    if dates != sorted(set(dates)):
        raise ValueError('Duplicate or unordered archive dates')
    if meta['frequency'] != 'daily' or any(date not in sessions for date in dates):
        raise ValueError('Non-native frequency or unverified trading date')
    valid = [row for row in points if row['value'] is not None]
    if any(isinstance(row['value'], bool) or not isinstance(row['value'], (int, float))
           or not math.isfinite(row['value']) for row in valid):
        raise ValueError('Invalid native value')
    if len(valid) != meta['count'] or not valid:
        raise ValueError('Actual native observation count differs from catalog')
    # Object bounds can include leading/trailing nulls in another metric.
    expected = {date for date in sessions if dates[0] <= date <= dates[-1]}
    absent = expected - set(dates)
    nulls = {row['date'] for row in points if row['value'] is None}
    trailing = {date for date in sessions if date > valid[-1]['date']}
    return {**{k: meta.get(k) for k in ('id', 'symbol', 'objectLabel', 'sourceId', 'code', 'metric', 'source')},
        'first': valid[0]['date'], 'last': valid[-1]['date'], 'valid': len(valid),
        'explicitNulls': sorted(nulls), 'absentSessions': sorted(absent),
        'gapDates': sorted(nulls | absent), 'trailingUnobservedSessions': sorted(trailing), 'recoverable': []}


def read_public(base, path, params):
    for attempt in range(3):
        try:
            response = requests.get(base + path, params=params, timeout=45)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as exc:
            if getattr(exc.response, 'status_code', 0) in (401, 403, 404) or attempt == 2:
                raise
            time.sleep(.5 * 2 ** attempt)


def original_values(meta, gaps, sessions):
    client = ValuationClient()
    code, source, metric = meta['code'], meta['sourceId'], meta['metric']
    if source in ('funddb_pb', 'funddb_yield'):
        _, rows = client.funddb_history(code, 'pb' if metric == 'pb' else 'xilv', sessions)
        return {row['date']: row['values'][metric] for row in rows}
    if source == 'csi':
        _, rows = client.csi(code)
        return {row['date']: row['values'][metric] for row in rows}
    if source == 'em_industry' and metric == 'pb':
        payload = client.get(EM, params={'reportName': 'RPT_VALUEINDUSTRY_DET',
            'columns': 'BOARD_NAME,BOARD_CODE,TRADE_DATE,PB_MRQ',
            'filter': f'(BOARD_CODE="{code}")(TRADE_DATE>=\'{min(gaps)}\')(TRADE_DATE<=\'{max(gaps)}\')',
            'pageSize': 5000, 'pageNumber': 1, 'sortColumns': 'TRADE_DATE', 'sortTypes': '1'}).json()
        return industry_gap_values(payload, meta)
    raise ValueError('No same-source native gap adapter')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='https://thisisatemplinkurlfortestverify.660415.xyz')
    parser.add_argument('--report', required=True)
    args = parser.parse_args()
    base = args.base_url.rstrip('/')
    if not base.startswith('https://'):
        raise ValueError('Public audit requires HTTPS')
    catalog = read_public(base, '/api/finance/macro', {'group': 'valuation'})
    targets = [row for row in catalog['series'] if row.get('metric') in METRICS]
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
    sessions = ValuationClient().trading_dates(min(row['firstDate'] for row in targets), today)

    def check(meta):
        try:
            params = {'id': meta['id'], 'from': meta['firstDate'], 'to': meta['lastDate'], 'resolution': 'daily'}
            points = []
            for page in range(101):
                payload = read_public(base, '/api/finance/macro/series', params)
                if not payload.get('success') or payload.get('resolution') != 'daily':
                    raise ValueError('Archive response unavailable/non-daily')
                points.extend(payload.get('points', []))
                next_from = payload.get('nextFrom')
                if not next_from:
                    break
                if page == 100 or next_from <= params['from']:
                    raise ValueError('Archive pagination incomplete')
                params['from'] = next_from
            result = analyse_points(meta, points, sessions)
            gaps = set(result['gapDates']) | set(result['trailingUnobservedSessions'])
            if gaps and meta['sourceId'] == 'funddb_pb' and meta['code'] == '931151':
                result['sourceCheck'] = 'retain photovoltaic PB breaks as requested'
            elif gaps:
                original = original_values(meta, gaps, sessions)
                result['recoverable'] = [{'date': date, 'value': original[date]} for date in sorted(gaps)
                    if isinstance(original.get(date), (int, float)) and not isinstance(original.get(date), bool)
                    and math.isfinite(original[date])]
                result['sourceCheck'] = 'same original provider/code/metric re-read'
            return result
        except Exception as exc:
            return {'id': meta['id'], 'error': str(exc)}

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(check, targets):
            results.append(result)
            if len(results) % 20 == 0:
                print('Checked', len(results), '/', len(targets), flush=True)
    summary = {'storage': 'kv', 'readOnly': True, 'series': len(results),
        'errors': sum('error' in row for row in results),
        'withGaps': sum(bool(row.get('gapDates')) for row in results),
        'olderThanLatestSession': sum(bool(row.get('trailingUnobservedSessions')) for row in results),
        'recoverable': sum(len(row.get('recoverable', [])) for row in results),
        'bySource': dict(Counter(row.get('sourceId', 'error') for row in results))}
    report = Path(args.report); report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps({'summary': summary, 'series': results}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    for row in results:
        if row.get('gapDates') or row.get('trailingUnobservedSessions') or row.get('error'):
            print(json.dumps({k: v for k, v in row.items() if k not in ('gapDates', 'explicitNulls', 'absentSessions', 'trailingUnobservedSessions')}
                | {'gaps': len(row.get('gapDates', [])), 'trailingUnobserved': len(row.get('trailingUnobservedSessions', []))}, ensure_ascii=False), flush=True)
    return int(summary['errors'] > 0)


if __name__ == '__main__':
    raise SystemExit(main())

"""Audit every published macro series through read-only public interfaces.

No credentials, SQL client, writes to remote storage, interpolation or estimates.
Generated reports/snapshots live in ignored artifacts, not in source control.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import math
import time
from pathlib import Path

import requests

HISTORY_START = '0001-01-01'


def request(session, url, params=None):
    for attempt in range(3):
        try:
            response = session.get(url, params=params, timeout=55)
            response.raise_for_status()
            result = response.json()
            if result.get('success') is False or not isinstance(result, dict):
                raise ValueError('Invalid archive response')
            return result
        except (requests.RequestException, ValueError):
            if attempt == 2:
                raise
            time.sleep(1 + attempt * 2)


def summarize(payload):
    points = payload.get('points', [])
    valid = [p for p in points if isinstance(p.get('value'), (int, float))
             and not isinstance(p['value'], bool) and math.isfinite(p['value'])]
    dates = [p['date'] for p in valid]
    return {'count': len(valid), 'first': min(dates, default=None), 'last': max(dates, default=None),
            'resolution': payload.get('resolution'), 'duplicates': len(dates) - len(set(dates)),
            'nulls': len(points) - len(valid), 'storage': payload.get('storage', 'existing-public-archive')}


def fetch_complete(session, endpoint, sid, resolution='auto'):
    """Page across older interfaces' 2,000-row boundary; never silently stop there."""
    points, cursor = {}, HISTORY_START
    for _ in range(100):
        payload = request(session, endpoint, {'id': sid, 'from': cursor, 'resolution': resolution})
        batch = payload.get('points', [])
        for point in batch:
            if point['date'] in points and points[point['date']] != point:
                raise ValueError('Conflicting duplicate observation dates')
            points[point['date']] = point
        if len(batch) != 2000 or payload.get('storage') == 'kv':
            return {**payload, 'points': [points[d] for d in sorted(points)]}
        last = max(p['date'] for p in batch)
        following = (dt.date.fromisoformat(last) + dt.timedelta(days=1)).isoformat()
        if following <= cursor:
            raise ValueError('Archive pagination made no progress')
        cursor = following
    raise RuntimeError('History pagination exceeds explicit safety bound; not marked complete')


def inspect_series(base, metadata):
    session = requests.Session()
    session.trust_env = False
    endpoint = base.rstrip('/') + '/series'
    row = {k: metadata.get(k) for k in ('id', 'group', 'metric', 'label', 'frequency', 'unit', 'source', 'quality')}
    payloads = {}
    try:
        default = request(session, endpoint, {'id': metadata['id']})
        row['default'] = summarize(default)
        native = fetch_complete(session, endpoint, metadata['id'])
        row['full'] = summarize(native)
        payloads['full'] = native
        # Older daily archives deliberately retain only two years of native
        # points. Inspect monthly rollups as well, but do not label them daily.
        if metadata.get('frequency') == 'daily' and native.get('storage') != 'kv':
            daily = fetch_complete(session, endpoint, metadata['id'], 'daily')
            row['native'] = summarize(daily)
            payloads['native'] = daily
        row['requestTruncation'] = bool(row['default']['first'] and row['full']['first']
            and row['default']['first'] > row['full']['first'])
        row['nativeRetentionLoss'] = bool(row.get('native', {}).get('first') and row['full']['first']
            and row['native']['first'] > row['full']['first'])
        row['status'] = 'ok' if row['full']['count'] else 'empty'
    except Exception as exc:
        row.update(status='error', error=str(exc)[:240])
    return row, payloads


def merge_catalogs(catalogs):
    combined = {}
    for catalog in catalogs:
        rows = catalog['series']
        if len(rows) != len({row['id'] for row in rows}):
            raise ValueError('Duplicate series IDs in published overview')
        combined.update({row['id']: row for row in rows})
    return list(combined.values())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', default='https://thisisatemplinkurlfortestverify.660415.xyz/api/finance/macro')
    parser.add_argument('--overview', help='Optional overview URL when it differs from the series base (estate)')
    parser.add_argument('--extra-overview', action='append', default=[], help='Merge additional KV overview catalogs by exact series ID')
    parser.add_argument('--report', default='artifacts/macro-history-audit.json')
    parser.add_argument('--snapshot', default='artifacts/macro-history-snapshot.json')
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--markdown', help='Also write a per-series human-readable audit')
    args = parser.parse_args()
    session = requests.Session(); session.trust_env = False
    overview = request(session, args.overview or args.base)
    catalogs = [overview] + [request(session, url) for url in args.extra_overview]
    overview = {**overview, 'series': merge_catalogs(catalogs)}
    catalog = overview['series']
    rows, snapshots = [], {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(4, args.workers))) as pool:
        futures = [pool.submit(inspect_series, args.base, row) for row in catalog]
        for future in concurrent.futures.as_completed(futures):
            row, data = future.result(); rows.append(row); snapshots[row['id']] = data
            if len(rows) % 25 == 0 or row['status'] != 'ok':
                print(json.dumps({'checked': len(rows), 'total': len(catalog), 'last': row['id'], 'status': row['status']}, ensure_ascii=False), flush=True)
    rows.sort(key=lambda r: r['id'])
    report = {'checkedAt': dt.datetime.now(dt.timezone.utc).isoformat(), 'base': args.base,
              'total': len(catalog), 'groups': len({r['group'] for r in catalog}),
              'ok': sum(r['status'] == 'ok' for r in rows),
              'errors': sum(r['status'] == 'error' for r in rows),
              'empty': sum(r['status'] == 'empty' for r in rows),
              'requestTruncations': sum(bool(r.get('requestTruncation')) for r in rows),
              'nativeRetentionLosses': sum(bool(r.get('nativeRetentionLoss')) for r in rows), 'series': rows}
    for path, value in [(args.report, report), (args.snapshot, {'overview': overview, 'series': snapshots})]:
        target = Path(path); target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    if args.markdown:
        write_markdown(report, args.markdown)
    print(json.dumps({k: v for k, v in report.items() if k != 'series'}, ensure_ascii=False), flush=True)
    return int(report['errors'] > 0)


def write_markdown(report, filename):
    lines = ['# 宏观历史逐条审计', '', f"只读核查时间（UTC）：{report['checkedAt']}。共 {report['total']} 条序列、{report['groups']} 个分组。",
             '', f"有效 {report['ok']}；错误 {report['errors']}；空序列 {report['empty']}；默认请求截短 {report['requestTruncations']}；旧原始频率保留期损失 {report['nativeRetentionLosses']}。",
             '', '这是逐条接口覆盖审计，不把月度汇总称为原始日价；不把缺期计为零，也不把来源提供的估计序列改称实测。',
             '', '表内首尾日期是实际观测，不是查询参数或界面时间选项。`汇总` 表示早期原始频率已压缩；该问题与请求截短分别记录。', '']
    groups = sorted({r['group'] for r in report['series']})
    for group in groups:
        lines += [f'## {group}', '', '| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |', '| --- | --- | --- | --- | ---: | --- | --- |']
        for row in report['series']:
            if row['group'] != group:
                continue
            full = row.get('full', {})
            label = str(row.get('label', '')).replace('|', '／')
            lines.append(f"| `{row['id']}`<br>{label} | {row['frequency']} / {full.get('resolution', '失败')} | {full.get('first', '—')} | {full.get('last', '—')} | {full.get('count', 0)} | {'是' if row.get('requestTruncation') else '否'} | {'汇总' if row.get('nativeRetentionLoss') else '—'} |")
        lines.append('')
    target = Path(filename); target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('\n'.join(lines) + '\n', encoding='utf-8')


if __name__ == '__main__':
    raise SystemExit(main())

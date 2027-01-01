"""ChinaBond 3Y AAA short/medium-term notes minus 3Y Treasury, in basis points."""
import argparse
import datetime as dt
import json
import math
import re
import sys
from decimal import Decimal
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.finance_book import PREFIX, put_checked, read, require_enabled

KEY = PREFIX + 'credit-spread'
CST = dt.timezone(dt.timedelta(hours=8))
BASE = 'https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/'
NOTES = '中债中短期票据收益率曲线(AAA)'
GOVT = '中债国债收益率曲线'


def iso_date(value):
    if not isinstance(value, str) or dt.date.fromisoformat(value).isoformat() != value:
        raise ValueError('Invalid ChinaBond date')
    return value


def curves(html, history=False):
    """Both official pages have a named tenor column, not a fixed column number."""
    soup = BeautifulSoup(html, 'html.parser')
    tables = soup.select('#gjqxData table')
    if len(tables) != 1 or tables[0].select('[colspan], [rowspan]'):
        raise ValueError('Missing or ambiguous ChinaBond yield table')
    rows = [[''.join(cell.get_text().split()) for cell in tr.find_all(['td', 'th'], recursive=False)]
            for tr in tables[0].find_all('tr')]
    if not rows or rows[0].count('3年') != 1:
        raise ValueError('Expected one three-year column')
    header, data = rows[0], rows[1:]
    index = header.index('3年')
    if history:
        if header[:2] != ['曲线名称', '日期']:
            raise ValueError('Unexpected ChinaBond history header')
    else:
        match = re.fullmatch(r'(\d{4}-\d{2}-\d{2})\(%\)', header[0])
        if not match:
            raise ValueError('Missing ChinaBond date or percentage unit')
        day = iso_date(match[1])
        picker = soup.select_one('#gzr')
        if picker and picker.get('value') != day:
            raise ValueError('Inconsistent ChinaBond dates')
    by_day = {}
    for fields in data:
        if len(fields) != len(header):
            raise ValueError('Misaligned ChinaBond table')
        if fields[0] not in (NOTES, GOVT):
            continue  # The commercial bank AAA curve is not the note curve.
        if history:
            day = iso_date(fields[1])
        values = by_day.setdefault(day, {})
        if fields[0] in values or not re.fullmatch(r'[+-]?\d+(?:\.\d{1,4})?', fields[index]):
            raise ValueError('Duplicate or invalid ChinaBond yield: ' + day)
        values[fields[0]] = Decimal(fields[index])
    if not by_day or any(set(pair) != {NOTES, GOVT} for pair in by_day.values()):
        raise ValueError('Missing same-date ChinaBond pair')
    return by_day


def get(session, path, **params):
    response = session.get(BASE + path, params={**params, 'locale': 'cn_ZH'}, timeout=(5, 18))
    response.raise_for_status()
    return response.content.decode('utf-8')


def collect(session, now, dry_run=False):
    now = now.astimezone(CST)
    if not dry_run and now.hour < 18:
        return []
    # The public table is released at 17:30 Beijing time on business days.
    # On holidays keep its actual date, never relabel it with the fetch date.
    latest = curves(get(session, 'more'))
    end = next(iter(latest))
    day = dt.date.fromisoformat(end)
    if day > now.date() or (day == now.date() and now.hour < 18):
        raise ValueError('Unconfirmed ChinaBond closing date')
    start = (day - dt.timedelta(days=364)).isoformat()
    past = curves(get(session, 'historyQuery', startDate=start, endDate=end, gjqx=3, qxId='ycqx'), history=True)
    if min(past) < start or max(past) != end or past[end] != latest[end]:
        raise ValueError('ChinaBond date range or latest pair disagrees with daily table')
    # Both published yields are percentages. Subtract before converting to float.
    return [{'date': date, 'value': float((past[date][NOTES] - past[date][GOVT]) * 100)}
            for date in sorted(past)]


def validate(rows, through, archived=False):
    if not isinstance(rows, list):
        raise ValueError('Expected credit spread rows')
    last = ''
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'date', 'value'} and not (
                archived and set(row) == {'date', 'value', 'revisions'}):
            raise ValueError('Unexpected credit spread fields')
        date = iso_date(row['date'])
        if not last < date <= through:
            raise ValueError('Unordered or future credit spread date')
        last = date
        revisions = row.get('revisions', [])
        if not isinstance(revisions, list):
            raise ValueError('Invalid credit spread revisions')
        values = revisions + [row['value']]
        if (any(type(x) not in (int, float) or not math.isfinite(x) for x in values)
                or any(x == y for x, y in zip(values, values[1:]))):
            raise ValueError('Invalid or repeated credit spread value')


def publish(kv, rows, now):
    now = now.astimezone(CST)
    if now.hour < 18 or not rows:
        raise ValueError('No confirmed daily close')
    validate(rows, now.date().isoformat())
    require_enabled(kv)
    before = read(kv, KEY)
    book = json.loads(before) if before is not None else {'schema': 1, 'source': 'chinabond', 'rows': []}
    if (not isinstance(book, dict) or set(book) != {'schema', 'source', 'rows'} or
            type(book['schema']) is not int or book['schema'] != 1 or book['source'] != 'chinabond'):
        raise ValueError('Incompatible credit spread archive')
    validate(book['rows'], rows[-1]['date'], archived=True)
    by_date = {row['date']: row for row in book['rows']}
    changed = False
    for row in rows:
        old = by_date.get(row['date'])
        if old is None:
            by_date[row['date']] = row
        elif old['value'] != row['value']:
            old.setdefault('revisions', []).append(old['value'])
            old['value'] = row['value']
        else:
            continue
        changed = True
    if not changed:
        return 'unchanged'
    book['rows'] = [by_date[d] for d in sorted(by_date)]
    if read(kv, KEY) != before:
        raise RuntimeError('Credit spread archive changed during collection')
    put_checked(kv, KEY, json.dumps(book, separators=(',', ':'), allow_nan=False))
    return 'updated'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true', help='Verify public data without KV access')
    args = parser.parse_args()
    with requests.Session() as session:
        session.trust_env = False  # public source; do not consult local netrc credentials
        session.mount('https://', HTTPAdapter(max_retries=Retry(
            total=2, backoff_factor=.5, status_forcelist=(500, 502, 503, 504), allowed_methods={'GET'})))
        rows = collect(session, dt.datetime.now(CST), args.dry_run)
    if not rows:
        print('Before 18:00 Beijing time; nothing written.')
        return
    if args.dry_run:
        validate(rows, dt.datetime.now(CST).date().isoformat())
        status = 'dry-run'
    else:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        status = publish(CloudflareKVClient(timeout_seconds=30, direct=True), rows, dt.datetime.now(CST))
    print(json.dumps({'status': status, 'sampleSize': len(rows), 'first': rows[0]['date'], 'latest': rows[-1]}))


if __name__ == '__main__':
    main()

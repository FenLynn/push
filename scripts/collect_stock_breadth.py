"""One verified daily breadth observation. No individual quotes leave memory."""
import argparse
import datetime as dt
import json
import math
import re
import statistics
import sys
from decimal import Decimal
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.finance_book import PREFIX, put_checked, read, require_enabled

KEY = PREFIX + 'stock-breadth'
CST = dt.timezone(dt.timedelta(hours=8))
SINA = 'https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.'
QUOTE = 'https://qt.gtimg.cn/q='
DAILY = 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='
MIN_SAMPLE = 4000


def get(session, url, **params):
    response = session.get(url, params=params, timeout=(5, 12))
    response.raise_for_status()
    return response


def closed_date(session, symbol):
    """Same-index dated unadjusted daily bar and post-close quote must agree."""
    data = get(session, DAILY + symbol + ',day,,,5,').json()['data'][symbol]
    bar, quote = data['day'][-1], data['qt'][symbol]
    timestamp = dt.datetime.strptime(quote[30], '%Y%m%d%H%M%S')
    day = dt.date.fromisoformat(bar[0])
    if (day != timestamp.date() or day.weekday() >= 5 or timestamp.hour < 15
            or quote[2] != symbol[2:] or Decimal(bar[2]) <= 0
            or Decimal(bar[2]) != Decimal(quote[3]) or Decimal(bar[5]) <= 0):
        raise ValueError('Unconfirmed closing session: ' + symbol)
    return day


def universe(session):
    """Use only Sina's hs_a identifiers, not its undated ticktime or returns."""
    def count():
        return int(get(session, SINA + 'getHQNodeStockCount', node='hs_a').json())

    total = count()
    if not MIN_SAMPLE <= total <= 20000:
        raise ValueError('Unexpected A-share universe size')
    codes = []
    for page in range(1, 253):
        rows = get(session, SINA + 'getHQNodeData', node='hs_a', page=page,
                   num=80, sort='symbol', asc=1).json()
        if rows is None or rows == []:
            break
        if not isinstance(rows, list) or len(rows) > 80:
            raise ValueError('Invalid universe response')
        codes.extend(row['symbol'] for row in rows)
    else:
        raise ValueError('Missing universe endpoint')
    # The public count may lag new listings. Never truncate to the counter.
    if (count() != total or not total <= len(codes) <= 20000 or len(set(codes)) != len(codes)
            or any(not re.fullmatch(r'(sh|sz|bj)\d{6}', code) for code in codes)
            or {code[:2] for code in codes} != {'sh', 'sz', 'bj'}):
        raise ValueError('Incomplete, duplicate or unstable A-share universe')
    return codes


def quote_rows(session, codes):
    for start in range(0, len(codes), 80):
        chunk = codes[start:start+80]
        raw = get(session, QUOTE + ','.join(chunk)).content.decode('gb18030')
        seen = set()
        for symbol, payload in re.findall(r'v_([a-z0-9]+)="([^"\r\n]*)";', raw):
            fields = payload.split('~')
            if symbol not in chunk or symbol in seen or len(fields) < 49 or fields[2] != symbol[2:]:
                raise ValueError('Invalid or duplicate Tencent quote: ' + symbol)
            seen.add(symbol)
            yield fields
        if seen != set(chunk):
            raise ValueError('Incomplete Tencent batch: ' + ','.join(sorted(set(chunk)-seen)[:3]))


def aggregate(day, rows):
    pct = []
    upper = lower = limits = 0
    for fields in rows:
        if Decimal(fields[6]) <= 0:
            continue  # Suspended or not traded; never count as flat.
        stamp = dt.datetime.strptime(fields[30], '%Y%m%d%H%M%S')
        if stamp.date() != day or stamp.hour < 15:
            raise ValueError('Mixed or intraday quote: ' + fields[2])
        close, previous = Decimal(fields[3]), Decimal(fields[4])
        if not (close.is_finite() and previous.is_finite() and close > 0 and previous > 0):
            raise ValueError('Invalid traded quote: ' + fields[2])
        pct.append((close - previous) * 100 / previous)
        # Actual limit prices, not a board- or ST-based percentage heuristic.
        hi, lo = Decimal(fields[47] or '0'), Decimal(fields[48] or '0')
        if hi > previous > lo > 0 and lo <= close <= hi:
            limits += 1
            upper += close == hi
            lower += close == lo
    if len(pct) < MIN_SAMPLE:
        raise ValueError('Insufficient traded A-share sample')
    return {'date': day.isoformat(), 'sampleSize': len(pct),
            'upCount': sum(x > 0 for x in pct), 'downCount': sum(x < 0 for x in pct),
            'medianChange': float(round(statistics.median(pct), 4)),
            'avgChange': float(round(statistics.mean(pct), 4)),
            'limitSampleSize': limits, 'limitUp': upper if limits else None,
            'limitDown': lower if limits else None}


def validate(row):
    day = dt.date.fromisoformat(row['date'])
    size, limits = row['sampleSize'], row['limitSampleSize']
    if (day.isoformat() != row['date'] or day.weekday() >= 5
            or any(type(row[k]) is not int or row[k] < 0
                   for k in ('sampleSize', 'limitSampleSize', 'upCount', 'downCount'))
            or not MIN_SAMPLE <= size <= 20000 or limits > size
            or row['upCount'] + row['downCount'] > size
            or any(type(row[k]) not in (float, int) or not math.isfinite(row[k])
                   for k in ('medianChange', 'avgChange'))
            or (limits and (any(type(row[k]) is not int or row[k] < 0 for k in ('limitUp', 'limitDown'))
                            or row['limitUp'] > row['upCount'] or row['limitDown'] > row['downCount']
                            or row['limitUp'] + row['limitDown'] > limits))
            or (not limits and (row['limitUp'] is not None or row['limitDown'] is not None))):
        raise ValueError('Invalid daily breadth row')


def publish(kv, row, now):
    validate(row)
    if now.date().isoformat() != row['date'] or now.hour < 16:
        raise ValueError('Not the current closed trading day')
    require_enabled(kv)
    before = read(kv, KEY)
    book = json.loads(before) if before is not None else {'schema': 1, 'source': 'tencent', 'rows': []}
    if book['schema'] != 1 or book['source'] != 'tencent' or not isinstance(book['rows'], list):
        raise ValueError('Incompatible breadth archive')
    rows = book['rows']
    last = ''
    for old in rows:
        validate(old)
        if old['date'] <= last or old['date'] > row['date']:
            raise ValueError('Unordered or future breadth archive')
        last = old['date']
    if last == row['date']:
        # Retain the old values of changed fields only; never version the archive.
        previous = rows[-1]
        delta = {k: previous[k] for k in row if previous[k] != row[k]}
        if not delta:
            return 'unchanged'
        previous.setdefault('revisions', []).append({'at': now.isoformat(), 'previous': delta})
        previous.update(row)
    else:
        rows.append(row)
    if read(kv, KEY) != before:
        raise RuntimeError('Breadth archive changed during collection')
    put_checked(kv, KEY, json.dumps(book, separators=(',', ':'), allow_nan=False))
    return 'updated'


def collect(session, now, dry_run=False):
    if not dry_run and (now.hour < 16 or now.weekday() >= 5):
        return None
    sh, sz = (closed_date(session, symbol) for symbol in ('sh000001', 'sz399001'))
    if sh != sz or sh > now.date():
        raise ValueError('Shanghai and Shenzhen closing dates are inconsistent')
    if sh != now.date() and not dry_run:
        return None
    return aggregate(sh, quote_rows(session, universe(session)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true', help='Verify latest closing sample, no KV access')
    args = parser.parse_args()
    with requests.Session() as session:
        session.mount('https://', HTTPAdapter(max_retries=Retry(
            total=2, backoff_factor=.5, status_forcelist=(500, 502, 503, 504), allowed_methods={'GET'})))
        row = collect(session, dt.datetime.now(CST), args.dry_run)
    if not row:
        print('No confirmed same-day close; nothing written.')
        return
    validate(row)
    if args.dry_run:
        status = 'dry-run'
    else:
        from dotenv import load_dotenv
        from core.kv_client import CloudflareKVClient
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        status = publish(CloudflareKVClient(timeout_seconds=30, direct=True), row, dt.datetime.now(CST))
    print(json.dumps({'status': status, 'breadth': row}))


if __name__ == '__main__':
    main()

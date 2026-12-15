"""Public SPA read protocol; no account, database, synthetic fallback or date substitution."""
import base64
import datetime as dt
import hashlib
import hmac
import re
import secrets
import math
import os
import time
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

BASE = 'https://blmp.cdzjryb.com'
RESOURCE = '/fcytx/qsmzq-all-api/qsmzq-zfytx-api/zjryb_mrcj'
PUBLIC_PAGE = BASE + '/fplc_daas_portal/#/todayDeal'
BACKUP_PAGE = 'https://www.cdgoufang.com/'
CST = dt.timezone(dt.timedelta(hours=8))
RELAY_BASE = 'https://derp.660415.xyz:63542'
CITY_METRICS = {'newhome_count': '套', 'newhome_area': '平方米',
                'secondhand_count': '套', 'secondhand_area': '平方米'}


def gap_target(slot, now=None):
    """Only scheduled full-finance runs can cover a missed observation."""
    if not slot:
        return None
    try:
        planned = dt.datetime.fromisoformat(slot.replace('Z', '+00:00'))
    except ValueError:
        return None
    if not planned.tzinfo:
        return None
    planned = planned.astimezone(CST)
    now = (now or dt.datetime.now(CST)).astimezone(CST)
    delay = now - planned
    if not dt.timedelta(0) <= delay < dt.timedelta(minutes=75):
        return None
    # The scheduler ticks at :15 seconds. Match the Beijing minute, but
    # measure the freshness window from the original, unrounded instant.
    minute = planned.time().replace(second=0, microsecond=0)
    offset = {dt.time(7): 1, dt.time(12, 30): 1, dt.time(20): 0}.get(minute)
    if offset is None:
        return None
    return (planned.date() - dt.timedelta(days=offset)).isoformat()


def has_citywide_day(archive, day):
    """Use actual points, never a receipt or latest date. A real zero counts."""
    group = 'estate_chengdu_transactions'
    if group + ':' + day[:4] not in archive.original['parts']:
        return False
    series = archive.shard(group, day[:4])['series']
    for metric, unit in CITY_METRICS.items():
        row = series.get('estate.kvcore.' + group + '.' + metric, {})
        point = row.get('points', {}).get(day, {})
        if (row.get('frequency') != 'daily' or row.get('unit') != unit
                or point.get('date') != day or point.get('value') is None):
            return False
    return True


def chengdu_relay_config():
    """Optional local transport, mandatory when selected; never silently bypass it."""
    base = os.getenv('CHENGDU_RELAY_BASE_URL', '').strip().rstrip('/')
    secret = os.getenv('CHENGDU_RELAY_SECRET', '').strip()
    if not base and not secret:
        return None
    if not base:
        base = RELAY_BASE
    parsed = urlsplit(base)
    if (parsed.scheme != 'https' or parsed.hostname != 'derp.660415.xyz'
            or parsed.port != 63542 or parsed.path or parsed.query or parsed.fragment
            or parsed.username or parsed.password):
        raise ValueError('Chengdu relay must use the fixed HTTPS crawler endpoint')
    if not secret:
        raise ValueError('CHENGDU_RELAY_SECRET is not configured; direct fallback is disabled')
    return base, secret


def _official_response(response, relay):
    response.raise_for_status()
    if 300 <= response.status_code < 400:
        raise ValueError('Chengdu redirect refused; credentials were not forwarded')
    if relay and response.headers.get('X-Chengdu-Relay') != 'vps-caddy':
        raise ValueError('Chengdu relay response marker missing; verify Caddy deployment')
    return response


class ChengduSourcesUnavailable(ValueError):
    def __init__(self, channels):
        self.channels = channels
        super().__init__('Chengdu sources unavailable: ' + '; '.join(
            f'{key}: {value["error"]}' for key, value in channels.items()))


class ChengduNoObservation(ValueError):
    """A valid response explicitly lacks a usable observation for this date."""


class ChengduGatewayDenied(ChengduNoObservation):
    """Business denial in the official JSON, never an HTTP/relay failure."""


class ChengduBackupNotReady(ChengduNoObservation):
    """The public SSR shell loaded but did not publish an observation."""


class ChengduTransient(ValueError):
    """A temporary service failure, not an authorization or data error."""


def _check_gateway(payload):
    # The gateway can return HTTP 200 for BOTH denials and temporary errors.
    # Never log a response body or retry a denial with alternate credentials.
    for layer in (payload, payload.get('data') if isinstance(payload, dict) else None):
        if not isinstance(layer, dict):
            raise ValueError('Chengdu gateway response malformed')
        if layer.get('success') is True:
            continue
        code = str(layer.get('status') or layer.get('code') or '')
        message = str(layer.get('message') or layer.get('msg') or '')
        if code in ('401', '403') or re.search('未授权|无权限|拒绝访问|未登录|鉴权|unauthori[sz]ed|forbidden', message, re.I):
            raise ChengduGatewayDenied('Chengdu gateway denied client authorization')
        if code in ('408','429','500','502','503','504') or re.search('超时|繁忙|稍后再试|timeout', message, re.I):
            raise ChengduTransient('Chengdu gateway temporarily unavailable')
        raise ValueError('Chengdu public gateway did not confirm success')


def fetch_chengdu(session, date=None):
    # An explicit date is a historical request, not permission to relabel the
    # gateway's latest snapshot. The public endpoint currently ignores it.
    query_date = dt.date.fromisoformat(date).isoformat() if date is not None else dt.datetime.now(CST).date().isoformat()
    relay = chengdu_relay_config()
    auth = {'X-Crawler-Secret': relay[1]} if relay else {}
    response = _official_response(session.get(
        relay[0] + '/chengdu/time' if relay else BASE + '/fplc/Ticket/getTime',
        headers={'User-Agent': 'Mozilla/5.0', **auth},
        timeout=(8, 15), allow_redirects=False), relay)
    try:
        timestamp = str((response.json().get('data') or {}).get('timestamp') or '')
    except ValueError:
        match = re.search(r'<timestamp>\s*(\d+)\s*</timestamp>', response.text)
        timestamp = match[1] if match else ''
    if not timestamp.isdigit():
        raise ValueError('Chengdu public gateway timestamp missing')
    nonce = secrets.token_hex(4)
    # Signing key is published in the public SPA; this endpoint reads public statistics.
    signature = base64.b64encode(hmac.new(b'fuadoifhasucvvapdanf',
        f'{RESOURCE}:{timestamp}:{nonce}'.encode(), hashlib.md5).digest()).decode()
    response = _official_response(session.post(
        relay[0] + '/chengdu/transactions' if relay else BASE + '/fplc/Ticket/getDataWithLogin',
        json={'resource': RESOURCE, 'data': {'data': {'queryDate': query_date}}},
        headers={'User-Agent': 'Mozilla/5.0', 'X-Sign': signature, 'X-Timestamp': timestamp, 'X-Nonce': nonce,
                 'Referer': PUBLIC_PAGE, 'Origin': BASE, **auth},
        timeout=(8, 25), allow_redirects=False), relay)
    payload = response.json()
    _check_gateway(payload)
    rows = (payload.get('data') or {}).get('data')
    if not isinstance(rows, list):
        raise ValueError('Chengdu public rows missing')
    if date is not None:
        parse_chengdu(rows, expected_date=query_date)
    return rows


def parse_chengdu(rows, expected_date=None):
    if rows == []:
        raise ChengduNoObservation('Chengdu official daily list is empty')
    city = [r for r in rows if r.get('region_type') == '全市']
    if len(city) != 1:
        raise ValueError('Chengdu explicit citywide row missing/ambiguous')
    city = city[0]
    date = str(city.get('dated') or '')[:10]
    dt.date.fromisoformat(date)  # Never stamp an undated response with today's date.
    if date > dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat():
        raise ValueError('Chengdu observation is in the future')
    if expected_date is not None and date != dt.date.fromisoformat(expected_date).isoformat():
        raise ChengduNoObservation(f'Chengdu historical date mismatch: requested {expected_date}, returned {date}')
    return _residential_records(city, date), date


def _residential_records(item, date, prefix='', label_prefix=''):
    result = []
    for field, metric, label, unit in [
        ('spf_countnum', 'newhome_count', '新房住宅成交套数', '套'),
        ('clf_countnum', 'secondhand_count', '二手住宅成交套数', '套'),
        ('spf_area', 'newhome_area', '新房住宅成交面积', '平方米'),
        ('clf_area', 'secondhand_area', '二手住宅成交面积', '平方米')]:
        raw = item.get(field)
        if raw is None or isinstance(raw, bool) or str(raw).strip() == '':
            raise ValueError(f'Chengdu observation missing: {field}')
        value = float(raw)
        if not math.isfinite(value) or value < 0 or (unit == '套' and not value.is_integer()):
            raise ValueError(f'Chengdu observation invalid: {field}')
        result.append({'metric': prefix + metric, 'label': label_prefix + label, 'value': value, 'date': date,
                       'unit': unit, 'frequency': 'daily', 'quality': 'official'})
    return result


def parse_chengdu_regions(rows):
    """Only the two explicit official statistical regions, not individual districts.

    Require matching dates and additive counts/areas before archiving the split.
    Missing regions never become zero or a computed remainder.
    """
    totals, date = parse_chengdu(rows)
    records, by_metric = [], {}
    for name, prefix in [('中心城区', 'central_'), ('郊区新城', 'suburban_')]:
        candidates = [item for item in rows if item.get('region_type') == name]
        if len(candidates) != 1 or str(candidates[0].get('dated') or '')[:10] != date:
            raise ValueError('Chengdu explicit regions missing/duplicate or dates differ')
        values = _residential_records(candidates[0], date, prefix, name + '·')
        records.extend(values)
        by_metric[prefix] = {r['metric'].removeprefix(prefix): r['value'] for r in values}
    for total in totals:
        actual = sum(part[total['metric']] for part in by_metric.values())
        if abs(actual - total['value']) > (0 if total['unit'] == '套' else .021):
            raise ValueError('Chengdu regional sum differs from the official citywide total')
    return records


def parse_public_backup(html, now=None):
    """Read the public SSR tables, never execute Nuxt JS or infer missing zeros.

    The page's first_hand / second_hand data explicitly uses trade_apartment_cnt
    and trade_apartment_area. This is a republication, NOT official direct access.
    The advertised timestamp is the observation cutoff, not a final daily total.
    """
    now = now or dt.datetime.now(CST)
    soup = BeautifulSoup(html, 'html.parser')
    card = soup.select_one('.home-header .card')
    if not card or '数据来源于成都市城乡房产管理局' not in card.get_text('', strip=True):
        raise ValueError('Chengdu backup attribution/structure changed')
    stamps = re.findall(r'实时更新[：:]\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2})', card.get_text(' ', strip=True))
    if not stamps:
        raise ChengduBackupNotReady('Chengdu backup timestamp missing; unpopulated page and placeholder zeros are not observations')
    if len(stamps) != 1:
        raise ValueError('Chengdu backup timestamp ambiguous')
    if not all(field in html for field in ('first_hand:', 'second_hand:', 'trade_apartment_cnt:', 'trade_apartment_area:')):
        raise ValueError('Chengdu backup residential field contract changed')
    observed = dt.datetime.strptime(stamps[0], '%Y-%m-%d %H:%M').replace(tzinfo=CST)
    if observed > now + dt.timedelta(minutes=5) or now - observed > dt.timedelta(hours=48):
        raise ValueError('Chengdu backup timestamp stale/future')
    fields = {'region_type': '全市', 'dated': observed.date().isoformat()}
    found = set()
    for item in card.select('.stats > .item'):
        heading = item.select_one('.title')
        name = heading.get_text('', strip=True) if heading else ''
        prefix = {'商品房今日实时成交': 'spf', '二手房今日实时成交': 'clf'}.get(name)
        if not prefix:
            continue
        if prefix in found:
            raise ValueError('Chengdu backup duplicated transaction table')
        found.add(prefix)
        table = item.select_one('table')
        headers = [cell.get_text('', strip=True) for cell in table.select('thead th')] if table else []
        if headers.count('全市') != 1:
            raise ValueError('Chengdu backup explicit citywide column missing')
        city_index = headers.index('全市')
        parsed = set()
        for tr in table.select('tbody tr'):
            cells = [cell.get_text('', strip=True) for cell in tr.select('td')]
            key = {'套数(套)': 'countnum', '面积(㎡)': 'area'}.get(cells[0] if cells else '')
            if not key:
                continue
            if key in parsed or len(cells) != len(headers):
                raise ValueError('Chengdu backup table columns changed')
            parsed.add(key)
            value = cells[city_index].replace(',', '')
            if not re.fullmatch(r'\d+(?:\.\d+)?', value):
                raise ValueError('Chengdu backup citywide value missing')
            fields[f'{prefix}_{key}'] = value
            # Where both subdivisions are explicit, their sum must agree.
            parts = [cells[headers.index(label)].replace(',', '') for label in ('中心城区', '郊区新城') if label in headers]
            if len(parts) == 2 and all(re.fullmatch(r'\d+(?:\.\d+)?', part) for part in parts):
                if abs(sum(map(float, parts)) - float(value)) > (0 if key == 'countnum' else .021):
                    raise ValueError('Chengdu backup citywide/subdivision mismatch')
        if parsed != {'countnum', 'area'}:
            raise ValueError('Chengdu backup count/area missing')
    if found != {'spf', 'clf'}:
        raise ValueError('Chengdu backup requires both new and secondhand tables')
    records, date = parse_chengdu([fields])
    for record in records:
        record.update(quality='secondary', observedAt=observed.isoformat(timespec='seconds'),
                      observationStatus='intraday', sourceName='购房通公开成交页（转引成都房管数据）')
    return {'group': 'estate_chengdu_transactions', 'url': BACKUP_PAGE,
            'title': f'成都全市住宅成交 · 截至{stamps[0]}',
            'text': card.get_text(' ', strip=True), 'schema': 'chengdu-public-republication-v1',
            'source': '购房通公开成交页（转引成都房管数据）', 'records': records,
            'publishedDate': date, 'publishedAt': observed.isoformat(timespec='seconds')}


def _bounded(call, retry_unpopulated=False):
    for attempt in range(2):
        try:
            return call()
        except ChengduTransient:
            if attempt:
                raise
            time.sleep(5)
        except ChengduBackupNotReady:
            # HTTP 200 alone is not a successful observation. The SSR backend
            # sometimes leaves its timestamp and data empty; re-read once, but
            # run the complete scope/date/value validation again before ingest.
            if attempt or not retry_unpopulated:
                raise
            time.sleep(5)
        except requests.RequestException as exc:
            status = getattr(exc.response, 'status_code', None)
            # Never retry an explicit access denial or attempt to bypass it.
            if attempt or (status is not None and status not in (408, 429, 500, 502, 503, 504)):
                raise
            time.sleep(2)


def collect_chengdu(session, now=None, target_date=None):
    """Independent public fallback with provenance; official data wins per date."""
    now = now or dt.datetime.now(CST)
    if target_date is not None:
        target_date = dt.date.fromisoformat(target_date).isoformat()
        if target_date > now.date().isoformat():
            raise ValueError('Cannot recover future Chengdu data')
    channels, releases = {}, []
    try:
        raw_rows = _bounded(lambda: fetch_chengdu(session, target_date) if target_date else fetch_chengdu(session))
        records, date = parse_chengdu(raw_rows, expected_date=target_date)
        try:
            records.extend(parse_chengdu_regions(raw_rows))
            channels['regions'] = {'status': 'ok', 'date': date, 'scope': '中心城区 / 郊区新城'}
        except ValueError as exc:
            # Preserve valid citywide observations when a regional breakdown
            # is absent or inconsistent. Never infer a regional observation.
            channels['regions'] = {'status': 'unavailable', 'error': str(exc)}
        if not target_date and now.date() - dt.date.fromisoformat(date) > dt.timedelta(days=2):
            raise ValueError('Chengdu official observation is stale')
        for record in records:
            record.update(sourceName='成都市住建公开日成交（住宅；按原统计区域）',
                          observationStatus='intraday' if date == now.date().isoformat() else 'daily')
        releases.append({'group': 'estate_chengdu_transactions', 'url': PUBLIC_PAGE,
            'title': f'成都市{date}全市住宅成交', 'text': str(records), 'schema': 'chengdu-citywide-residential-v1',
            'source': '成都市住建公开日成交（全市住宅）', 'records': records, 'publishedDate': None, 'publishedAt': None})
        channels['official'] = {'status': 'ok', 'date': date}
    except (requests.RequestException, ValueError, TypeError) as exc:
        channels['official'] = _unavailable(exc)
    channels['official']['transport'] = 'vps_relay' if (
        os.getenv('CHENGDU_RELAY_BASE_URL', '').strip() or os.getenv('CHENGDU_RELAY_SECRET', '').strip()
    ) else 'direct'
    # Official often publishes yesterday; also preserve today's live snapshot.
    if not releases or (not target_date and releases[-1]['records'][0]['date'] < now.date().isoformat()):
        try:
            def read_backup():
                response = session.get(BACKUP_PAGE, timeout=(8, 20))
                response.raise_for_status()
                response.encoding = 'utf-8'
                return parse_public_backup(response.text, now)
            backup = _bounded(read_backup, retry_unpopulated=True)
            if target_date and backup['publishedDate'] != target_date:
                raise ChengduNoObservation('Backup cutoff does not match recovery date')
            releases.append(backup)
            channels['public_backup'] = {'status': 'ok', 'date': backup['publishedDate'], 'observedAt': backup['publishedAt']}
        except (requests.RequestException, ValueError, TypeError) as exc:
            channels['public_backup'] = _unavailable(exc)
    if not releases:
        raise ChengduSourcesUnavailable(channels)
    return releases, channels


def _unavailable(exc):
    result = {'status': 'unavailable', 'error': type(exc).__name__ + ': ' + str(exc)[-140:]}
    if isinstance(exc, ChengduNoObservation):
        result['reason'] = 'gateway_denied' if isinstance(exc, ChengduGatewayDenied) else 'no_observation'
    return result

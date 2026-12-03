"""Public SPA read protocol; no account, database, synthetic fallback or date substitution."""
import base64
import datetime as dt
import hashlib
import hmac
import re
import secrets
import math

BASE = 'https://blmp.cdzjryb.com'
RESOURCE = '/fcytx/qsmzq-all-api/qsmzq-zfytx-api/zjryb_mrcj'


def fetch_chengdu(session, date=None):
    response = session.get(BASE + '/fplc/Ticket/getTime', timeout=20)
    response.raise_for_status()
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
    query_date = date or dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
    response = session.post(BASE + '/fplc/Ticket/getDataWithLogin',
        json={'resource': RESOURCE, 'data': {'data': {'queryDate': query_date}}},
        headers={'X-Sign': signature, 'X-Timestamp': timestamp, 'X-Nonce': nonce,
                 'Referer': BASE + '/fplc_daas_portal/#/todayDeal', 'Origin': BASE}, timeout=30)
    response.raise_for_status()
    payload = response.json()
    if not payload.get('success') or not (payload.get('data') or {}).get('success'):
        raise ValueError('Chengdu public gateway did not confirm success')
    rows = (payload.get('data') or {}).get('data')
    if not isinstance(rows, list):
        raise ValueError('Chengdu public rows missing')
    return rows


def parse_chengdu(rows):
    city = [r for r in rows if r.get('region_type') == '全市']
    if len(city) != 1:
        raise ValueError('Chengdu explicit citywide row missing/ambiguous')
    city = city[0]
    date = str(city.get('dated') or '')[:10]
    dt.date.fromisoformat(date)  # Never stamp an undated response with today's date.
    if date > dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat():
        raise ValueError('Chengdu observation is in the future')
    result = []
    for field, metric, label, unit in [
        ('spf_countnum', 'newhome_count', '新房住宅成交套数', '套'),
        ('clf_countnum', 'secondhand_count', '二手住宅成交套数', '套'),
        ('spf_area', 'newhome_area', '新房住宅成交面积', '平方米'),
        ('clf_area', 'secondhand_area', '二手住宅成交面积', '平方米')]:
        raw = city.get(field)
        if raw is None or isinstance(raw, bool) or str(raw).strip() == '':
            raise ValueError(f'Chengdu observation missing: {field}')
        value = float(raw)
        if not math.isfinite(value) or value < 0 or (unit == '套' and not value.is_integer()):
            raise ValueError(f'Chengdu observation invalid: {field}')
        result.append({'metric': metric, 'label': label, 'value': value, 'date': date,
                       'unit': unit, 'frequency': 'daily', 'quality': 'official'})
    return result, date

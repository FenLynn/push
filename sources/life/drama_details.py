"""Shared per-series metadata: verified Douban names, no translation guesses."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Lock
from time import monotonic, sleep
import re
import json
from pathlib import Path
import unicodedata
from urllib.parse import urlencode, quote

import requests
from bs4 import BeautifulSoup
from .catalog import clean, image_url, public_url
from .netflix import age_hours
from .schedule import slot_name
from .localization import is_chinese, prefer_chinese

MAX_TITLES = 120
# Verified initial matches; successful live/cache results always take precedence.
VERIFIED_NAMES = json.loads(Path(__file__).with_name('drama_names.json').read_text(encoding='utf-8'))
COUNTRIES = {'KR': '韩国', 'US': '美国', 'GB': '英国', 'CN': '中国大陆', 'JP': '日本'}
GENRES = {'Drama': '剧情', 'Comedy': '喜剧', 'Romance': '爱情', 'Thriller': '惊悚', 'Crime': '犯罪', 'Mystery': '悬疑', 'Fantasy': '奇幻', 'Action': '动作', 'Adventure': '冒险', 'Science-Fiction': '科幻', 'Family': '家庭', 'Legal': '律政', 'Medical': '医疗', 'History': '历史', 'War': '战争', 'Supernatural': '超自然'}
_lock = Lock()
_last_request = 0.0
_douban_blocked_until = 0.0


def series_key(item):
    match = re.search(r'https://www\.tvmaze\.com/shows/(\d+)(?:/|$)', item.get('url', ''))
    return f'tvmaze:{match.group(1)}' if match else item.get('url') or f"{item.get('region')}:{item.get('network')}:{item.get('name')}"


def normalized(value):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', str(value or '')).casefold())


def get_json(url, params=None):
    global _last_request, _douban_blocked_until
    with _lock:
        if 'm.douban.com/' in url and monotonic() < _douban_blocked_until:
            raise requests.RequestException('Douban temporarily unavailable')
        sleep(max(0, .35 - (monotonic() - _last_request)))
        _last_request = monotonic()
    if params:
        url += '?' + urlencode(params, quote_via=quote)
    response = requests.get(url, headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://m.douban.com/'}, timeout=7)
    if 'm.douban.com/' in url and response.status_code in (403, 418, 429):
        _douban_blocked_until = monotonic() + 120
    response.raise_for_status()
    return response.json()


def douban_match(detail, origin):
    if not (detail.get('is_tv') or detail.get('subtype') == 'tv'):
        return False
    original_names = {normalized(name) for name in [origin.get('originalName'), *origin.get('aliases', [])] if name}
    douban_names = {normalized(name) for name in [detail.get('title'), detail.get('original_title'), *detail.get('aka', [])] if name}
    if not original_names.intersection(douban_names):
        return False
    if origin.get('year') and str(detail.get('year') or '') != str(origin['year']):
        return False
    country = COUNTRIES.get(origin.get('countryCode'))
    if country and detail.get('countries') and country not in detail['countries']:
        return False
    return True


def search_match(query, origin, request=get_json, deadline=float('inf')):
    data = request('https://m.douban.com/rexxar/api/v2/search/movie', {'q': query, 'start': 0, 'count': 5})
    candidates = {}
    for row in data.get('items') or []:
        item = row.get('target') or {}
        sid = str(item.get('id') or '')
        if row.get('target_type') != 'tv' or not sid.isdigit():
            continue
        if origin.get('year') and str(item.get('year') or '') != str(origin['year']):
            continue
        candidates[sid] = item
    # Do not guess the first hit when a title is too ambiguous to verify cheaply.
    if len(candidates) > 3:
        return None
    matches = {}
    for sid in candidates:
        if monotonic() >= deadline:
            return None
        detail = request(f'https://m.douban.com/rexxar/api/v2/movie/{sid}')
        if douban_match(detail, origin):
            matches[sid] = detail
    return next(iter(matches.items())) if len(matches) == 1 else None


def fetch_title(seed, old, now, deadline, request=get_json):
    stamp = now.isoformat(timespec='seconds')
    result = dict(old)
    key = series_key(seed)
    if age_hours(old.get('originUpdatedAt'), now) >= 30 * 24:
        result.update({'originalName': clean(seed.get('name')), 'sourceUrl': public_url(seed.get('url')), 'countryCode': seed.get('region') if seed.get('region') in COUNTRIES else ''})
        if key.startswith('tvmaze:'):
            show = request(f'https://api.tvmaze.com/shows/{key.split(":")[1]}', {'embed': 'cast'})
            network = show.get('network') or show.get('webChannel') or {}
            origin = {
                'originalName': clean(show.get('name') or seed.get('name')),
                'year': str(show.get('premiered') or '')[:4],
                'countryCode': (network.get('country') or {}).get('code') or result.get('countryCode', ''),
                'officialUrl': public_url(show.get('officialSite')),
                'image': image_url((show.get('image') or {}).get('medium')),
                'intro': clean(BeautifulSoup(show.get('summary') or '', 'html.parser').get_text(' ', strip=True), 1000),
                'actors': [clean((row.get('person') or {}).get('name'), 60) for row in (show.get('_embedded') or {}).get('cast', [])[:6]],
                'genres': ' / '.join(GENRES.get(genre, genre) for genre in show.get('genres') or [])[:140],
                'slot': slot_name((show.get('schedule') or {}).get('days')),
            }
            # A transient Douban failure must not replace verified Chinese details.
            result.update({k: v for k, v in origin.items() if not result.get('nameZh') or k in ('originalName', 'countryCode', 'slot')})
        result['originUpdatedAt'] = stamp
    if seed.get('region') == 'CN' and key.startswith('tvmaze:') and 'aliases' not in result and monotonic() < deadline:
        try:
            aliases = request(f'https://api.tvmaze.com/shows/{key.split(":")[1]}/akas')
            result['aliases'] = [clean(row.get('name')) for row in aliases if (row.get('country') or {}).get('code') in ('CN', 'TW', 'HK')][:8]
        except (requests.RequestException, ValueError, TypeError):
            pass
    if seed.get('region') == 'CN' and not result.get('nameZh'):
        native = next((name for name in result.get('aliases', []) if re.search(r'[\u4e00-\u9fff]', name)), '')
        if native:
            result.update({'nameZh': native, 'titleSource': 'TVmaze 中文别名'})
    if monotonic() >= deadline:
        return result
    try:
        query = result.get('nameZh') if seed.get('region') == 'CN' else ''
        if str(result.get('doubanId') or '').isdigit():
            detail = request(f'https://m.douban.com/rexxar/api/v2/movie/{result["doubanId"]}')
            match = (str(result['doubanId']), detail) if douban_match(detail, {**result, 'aliases': [*result.get('aliases', []), result.get('nameZh', '')]}) else None
        else:
            match = search_match(query or result.get('originalName') or seed['name'], result, request, deadline)
        if not match and seed.get('region') != 'CN' and key.startswith('tvmaze:') and monotonic() < deadline:
            if 'aliases' not in result:
                aliases = request(f'https://api.tvmaze.com/shows/{key.split(":")[1]}/akas')
                result['aliases'] = [clean(row.get('name')) for row in aliases if (row.get('country') or {}).get('code') in ('KR', 'CN', 'TW', 'HK')][:8]
            query = next((name for name in result.get('aliases', []) if normalized(name) != normalized(result.get('originalName'))), '')
            if query and monotonic() < deadline:
                match = search_match(query, result, request, deadline)
        result['localizationAttemptedAt'] = stamp
        result['doubanRatingAttemptedAt'] = stamp
        result['matchState'] = 'cached' if result.get('nameZh') else 'unmatched'
        if match:
            sid, detail = match
            name = clean(detail.get('title'))
            if is_chinese(name):
                result.update({
                    'nameZh': name, 'canonicalId': f'douban:{sid}', 'doubanId': sid,
                    'doubanUrl': f'https://movie.douban.com/subject/{sid}/',
                    'image': image_url((detail.get('pic') or {}).get('large')) or result.get('image', ''),
                    'intro': prefer_chinese(result.get('intro'), clean(detail.get('intro'), 1100)),
                    'actors': prefer_chinese(result.get('actors'), [clean(actor.get('name'), 60) for actor in detail.get('actors') or []][:6]),
                    'creators': prefer_chinese(result.get('creators'), ' / '.join(clean(actor.get('name'), 60) for actor in (detail.get('directors') or [])[:3])),
                    'genres': prefer_chinese(result.get('genres'), ' / '.join(detail.get('genres') or [])[:140]),
                    'year': clean(detail.get('year'), 10), 'matchState': 'matched',
                    'matchMethod': 'exact-alias-year' if result.get('year') else 'exact-alias-country',
                    'detailSource': '豆瓣', 'detailUpdatedAt': stamp,
                    'titleSource': '豆瓣',
                    'aliases': list(dict.fromkeys([*result.get('aliases', []), clean(detail.get('original_title')), *[clean(name) for name in detail.get('aka') or []]]))[:12],
                    'doubanRate': (detail.get('rating') or {}).get('value') or '',
                    'doubanRatingCount': (detail.get('rating') or {}).get('count') or '', 'doubanRatingAt': stamp,
                })
    except (requests.RequestException, ValueError, TypeError, KeyError):
        result['localizationAttemptedAt'] = stamp
        result['doubanRatingAttemptedAt'] = stamp
        result['matchState'] = 'cached' if result.get('nameZh') else 'unavailable'
    return result


def enrich_schedule(schedule, previous, *, fetcher=fetch_title, now=None, budget=80, seconds=120):
    now = now or datetime.now(timezone.utc)
    old = (previous.get('tvSchedule') or {}).get('catalog') or {}
    seeds = {}
    for item in schedule.get('entries') or []:
        key = series_key(item)
        item['showKey'] = key
        seeds.setdefault(key, item)
    today = now.date().isoformat()
    seeds = dict(sorted(seeds.items(), key=lambda row: (
        {'CN': 0, 'KR': 1, 'Netflix': 2, 'US': 3}.get(row[1].get('region'), 4),
        not any(item.get('showKey') == row[0] and str(item.get('startsAt'))[:10] >= today for item in schedule.get('entries') or []))))
    catalog = {}
    for key, seed in seeds.items():
        prior = old.get(key)
        verified = VERIFIED_NAMES.get(key) or {}
        if not (isinstance(prior, dict) and prior.get('nameZh')) and normalized(verified.get('originalName')) == normalized(seed.get('name')):
            prior = {**(prior if isinstance(prior, dict) else {}), **verified}
        if isinstance(prior, dict):
            catalog[key] = dict(prior)
    pending = []
    for key, seed in seeds.items():
        info = catalog.get(key) or {}
        ttl = 30 * 24 if info.get('matchState') == 'matched' else 24 if info.get('matchState') in ('cached', 'unavailable') else 3 * 24
        if age_hours(info.get('localizationAttemptedAt'), now) >= ttl or info.get('doubanId') and age_hours(info.get('doubanRatingAttemptedAt'), now) >= 24:
            pending.append((key, seed))
    deadline = monotonic() + seconds
    def collect(row):
        key, seed = row
        if monotonic() >= deadline:
            return key, None
        try:
            return key, fetcher(seed, catalog.get(key) or {}, now, deadline)
        except (requests.RequestException, ValueError, TypeError, KeyError):
            return key, {**catalog.get(key, {}), 'originalName': seed['name'], 'localizationAttemptedAt': now.isoformat(timespec='seconds'), 'matchState': 'cached' if (catalog.get(key) or {}).get('nameZh') else 'unavailable'}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for key, info in pool.map(collect, pending[:budget]):
            if info:
                catalog[key] = info
    schedule['catalog'] = dict(list(catalog.items())[:MAX_TITLES])
    return schedule

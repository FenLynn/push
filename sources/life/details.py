"""Bounded, cached public descriptions. Browser selection never triggers scraping."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import re
import time
import requests

from .catalog import clean, image_url
from .localization import prefer_chinese

FIELDS = ('image', 'intro', 'year', 'genres', 'creators', 'duration', 'originalName', 'aliases', 'actors', 'doubanRate', 'doubanRatingCount', 'detailUpdatedAt', 'detailAttemptedAt')


def identity(item):
    if 'douban.com' not in item.get('url', '') and not re.match(r'(?:book_|movie_|tv_hot|show_hot)', item.get('source', '')):
        return None
    match = re.search(r'(?:subject/|dispatch/(?:movie|tv|book)/)(\d+)', item.get('url', ''))
    sid = match.group(1) if match else str(item.get('id') or '')
    kind = 'book' if 'book.douban.com' in item.get('url', '') or item.get('source', '').startswith('book') else 'movie'
    return (kind, sid) if sid.isdigit() else None


def age(stamp, now):
    try:
        return (now - datetime.fromisoformat(str(stamp).replace('Z', '+00:00'))).total_seconds()
    except (TypeError, ValueError):
        return float('inf')


def parse_details(data):
    def names(values):
        if isinstance(values, str):
            return clean(values, 180)
        return ' / '.join(clean(v.get('name') if isinstance(v, dict) else v, 60) for v in (values or [])[:5])
    return {
        'image': image_url((data.get('pic') or {}).get('large')),
        'intro': clean(data.get('intro'), 1100), 'year': clean(data.get('year'), 12),
        'genres': names(data.get('genres')), 'creators': names(data.get('directors') or data.get('author')),
        'duration': names(data.get('durations')),
        'originalName': clean(data.get('original_title')), 'aliases': [clean(name) for name in (data.get('aka') or [])[:8]],
        'actors': names(data.get('actors')), 'doubanRate': (data.get('rating') or {}).get('value') or '',
        'doubanRatingCount': (data.get('rating') or {}).get('count') or '',
    }


def fetch_details(key):
    kind, sid = key
    try:
        response = requests.get(f'https://m.douban.com/rexxar/api/v2/{kind}/{sid}',
                                headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://m.douban.com/'}, timeout=6)
        response.raise_for_status()
        data = response.json()
        # A challenge / error JSON must not renew a successful description.
        if not data.get('title') or not isinstance(data.get('intro'), str):
            return {}
        return parse_details(data)
    except (requests.RequestException, ValueError, TypeError):
        return {}


def enrich_lists(data, previous, fetcher=fetch_details, budget=48):
    now = datetime.now(timezone.utc); stamp = now.strftime('%Y-%m-%dT%H:%M:%SZ')
    cache = {}
    for items in previous.values():
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and (key := identity(item)):
                cache[key] = {**cache.get(key, {}), **{field: item[field] for field in FIELDS if item.get(field)}}
    targets = {}
    # Round-robin the top ten across lists, so one category cannot consume the budget.
    lists = [items[:10] for items in data.values() if isinstance(items, list)]
    for rank in range(10):
        for items in lists:
            if rank >= len(items):
                continue
            item = items[rank]; key = identity(item)
            if not key:
                continue
            old = cache.get(key, {})
            for field, value in old.items():
                if not item.get(field):
                    item[field] = value
            targets.setdefault(key, []).append(item)
    pending = [key for key, items in targets.items()
               if age(items[0].get('detailUpdatedAt'), now) >= 14 * 86400
               and age(items[0].get('detailAttemptedAt'), now) >= 86400][:budget]
    deadline = time.monotonic() + 40
    def fetch(key):
        return fetcher(key) if time.monotonic() < deadline else None
    with ThreadPoolExecutor(max_workers=3) as pool:
        for key, result in zip(pending, pool.map(fetch, pending)):
            if result is None:
                continue
            for item in targets[key]:
                item['detailAttemptedAt'] = stamp
                if result:
                    for field, value in result.items():
                        if value:
                            item[field] = prefer_chinese(item.get(field), value) if field in ('intro', 'creators', 'actors', 'genres', 'originalName') else value
                    item['detailUpdatedAt'] = stamp
    # Exact unambiguous title matching fills box-office posters without extra requests.
    by_name = {}
    for items in lists:
        for item in items:
            if identity(item) and item.get('image'):
                by_name.setdefault(clean(item.get('name')), {})[identity(item)] = item
    for items in data.values():
        if not isinstance(items, list):
            continue
        for item in items:
            matches = by_name.get(clean(item.get('name')), {})
            if not identity(item) and len(matches) == 1:
                match = next(iter(matches.values()))
                for key in FIELDS:
                    if match.get(key):
                        item[key] = prefer_chinese(item.get(key),match[key]) if key in ('intro','creators','actors','genres') else match[key]
                item['detailUrl'] = match.get('url', '')
    return data

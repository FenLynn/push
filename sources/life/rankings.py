"""Small optional Douban lists; one cached collection request per list/day."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from time import monotonic
import requests
from .catalog import clean, image_url
from .netflix import age_hours

EXTRA_LISTS = {
    'movieWeekly': ('movie_weekly_best', '一周口碑电影'),
    'tvChineseWeekly': ('tv_chinese_best_weekly', '华语口碑剧集'),
    'tvGlobalWeekly': ('tv_global_best_weekly', '全球口碑剧集'),
    'tvDomestic': ('tv_domestic', '热门国产剧'),
    'bookFiction': ('book_fiction', '虚构类图书'),
}


def fetch_ranking(collection):
    response = requests.get(f'https://m.douban.com/rexxar/api/v2/subject_collection/{collection}/items',
                            params={'start': 0, 'count': 10}, headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://m.douban.com/'}, timeout=8)
    response.raise_for_status(); response.encoding = 'utf-8'
    data = response.json()
    rows = data.get('subject_collection_items')
    if not isinstance(rows, list) or not rows:
        raise ValueError('Missing Douban ranking')
    result = []
    for item in rows[:10]:
        sid = str(item.get('id') or '')
        if not sid.isdigit() or not item.get('title'):
            continue
        host = 'book' if collection.startswith('book_') else 'movie'
        result.append({'id': sid, 'name': clean(item['title']), 'originalName': clean(item.get('original_title')),
                       'year': clean(item.get('year')), 'rate': (item.get('rating') or {}).get('value') or '',
                       'ratingCount': (item.get('rating') or {}).get('count') or '', 'detail': clean(item.get('card_subtitle')),
                       'url': f'https://{host}.douban.com/subject/{sid}/', 'source': collection,
                       'image': image_url((item.get('cover') or {}).get('url'))})
    if not result: raise ValueError('Empty ranking')
    return result


def collect_rankings(previous, *, fetcher=fetch_ranking, now=None):
    now = now or datetime.now(timezone.utc); stamp = now.isoformat(timespec='seconds')
    statuses = previous.get('sourceStatus') or {}; deadline = monotonic() + 25
    def collect(row):
        key, (collection, label) = row
        old = statuses.get(key) or {}; items = previous.get(key) or []
        base = {'source': collection, 'sourceLabel': f'豆瓣 · {label}', 'sourceUrl': f'https://m.douban.com/subject_collection/{collection}'}
        if items and old.get('state') == 'fresh' and age_hours(old.get('updatedAt'), now) < 20:
            return key, items, old
        try:
            if monotonic() >= deadline: raise ValueError('Budget exhausted')
            current = fetcher(collection)
            if not current: raise ValueError('Empty list')
            return key, current, {**base, 'state': 'fresh', 'updatedAt': stamp, 'attemptedAt': stamp}
        except (requests.RequestException, ValueError, TypeError):
            valid = items and age_hours(old.get('updatedAt'), now) < (14 * 24 if 'Weekly' in key or key == 'bookFiction' else 72)
            return key, items if valid else [], {**base, **old, 'state': 'cached' if valid else 'unavailable', 'attemptedAt': stamp}
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(collect, EXTRA_LISTS.items()))
    return {key: items for key, items, _ in rows}, {key: status for key, _, status in rows}

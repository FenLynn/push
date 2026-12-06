"""Current official Top 10 pages only: no historical downloads or per-title crawls."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import re

import requests
from bs4 import BeautifulSoup
from sources.life.catalog import clean, image_url, public_url

ROOT = 'https://www.netflix.com/tudum/top10'
LISTS = {
    'netflixMovieEnglish': ('全球英语电影', ''),
    'netflixMovieOther': ('全球非英语电影', '/films-non-english'),
    'netflixMovieKR': ('韩国地区电影', '/south-korea'),
    'netflixMovieUS': ('美国地区电影', '/united-states'),
    'netflixTvEnglish': ('全球英语剧集', '/tv'),
    'netflixTvOther': ('全球非英语剧集', '/tv-non-english'),
    'netflixTvKR': ('韩国地区剧集', '/south-korea/tv'),
    'netflixTvUS': ('美国地区剧集', '/united-states/tv'),
}


def age_hours(value, now):
    try:
        return max(0, (now - datetime.fromisoformat(str(value).replace('Z', '+00:00'))).total_seconds() / 3600)
    except (TypeError, ValueError):
        return float('inf')


def parse_netflix_page(html, key):
    soup = BeautifulSoup(html, 'html.parser')
    week = soup.select_one('[data-uia="top10-filters-week-select-selected"]')
    dates = re.findall(r'\d{1,2}/\d{1,2}/\d{2}', week.get_text() if week else '')
    if len(dates) != 2:
        raise ValueError('Missing official ranking week')
    period = ' — '.join(datetime.strptime(value, '%m/%d/%y').strftime('%Y-%m-%d') for value in dates)
    cards = {}
    for card in soup.select('[data-uia="top10-card"]'):
        logo = card.select_one('[data-uia="top10-card-logo"] img[alt]')
        link = card.select_one('a[data-uia="play-on-netflix-link"]')
        if logo and link:
            # The Watch destination is a real Netflix title ID, not a title search.
            match = re.search(r'/watch/(\d+)', link.get('href', ''))
            if match:
                cards[clean(logo.get('alt'))] = f'https://www.netflix.com/title/{match.group(1)}'
    items = []
    for row in soup.select('tr'):
        title = row.select_one('[data-uia="top10-table-row-title"]')
        name = title.select_one('button') if title else None
        rank = title.select_one('.rank') if title else None
        if not name or not rank or not rank.get_text().strip().isdigit():
            continue
        def number(field):
            node = row.select_one(f'[data-uia="top10-table-row-{field}"]')
            text = re.sub(r'[^\d]', '', node.get_text()) if node else ''
            return int(text) if text else None
        cover = title.select_one('img[src]')
        name = clean(name.get_text(' ', strip=True))
        item = {'name': name, 'rank': int(rank.get_text()), 'source': 'netflix',
                'period': period, 'url': public_url(cards.get(name) or cards.get(re.sub(r':\s*(?:Season\s+\d+.*|Limited Series)\s*$','',name,flags=re.I)) or ROOT + LISTS[key][1]),
                'image': image_url(cover.get('src')) if cover else '',
                'weeks': number('weeks'), 'detail': LISTS[key][0]}
        # Country charts publish ranks/weeks, not views. Missing metrics stay missing.
        for field, column in [('weeklyViews', 'views'), ('weeklyHours', 'hours')]:
            value = number(column)
            if value is not None:
                item[field] = value
        items.append(item)
    if len(items) != 10 or sorted(item['rank'] for item in items) != list(range(1, 11)):
        raise ValueError('Incomplete official Top 10')
    return sorted(items, key=lambda item: item['rank']), period


def fetch_page(key, headers):
    with requests.get(ROOT + LISTS[key][1], headers=headers, timeout=12, stream=True) as response:
        if response.status_code == 304:
            return None, '', {}
        response.raise_for_status()
        content = bytearray()
        for chunk in response.iter_content(32768):
            content.extend(chunk)
            if len(content) > 2_000_000:
                raise ValueError('Ranking page exceeded size limit')
        items, period = parse_netflix_page(content.decode('utf-8'), key)
        return items, period, {name: response.headers[name] for name in ('ETag', 'Last-Modified') if response.headers.get(name)}


def collect_netflix(previous, *, fetcher=fetch_page, now=None):
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat(timespec='seconds')
    old_status = previous.get('sourceStatus') or {}
    old_meta = previous.get('netflixMeta') or {}
    payload, statuses, metadata = {}, {}, {}

    def collect(key):
        label, path = LISTS[key]
        status = dict(old_status.get(key) or {})
        meta = dict(old_meta.get(key) or {})
        old = previous.get(key) or []
        info = {'source': 'netflix', 'sourceLabel': f'Netflix · {label}', 'sourceUrl': ROOT + path}
        if old and meta.get('linkSchema') == 2 and age_hours(meta.get('checkedAt'), now) < 20:
            return key, old, {**status, **info}, meta
        headers = {}
        if old and meta.get('linkSchema') == 2:
            if meta.get('ETag'):
                headers['If-None-Match'] = meta['ETag']
            elif meta.get('Last-Modified'):
                headers['If-Modified-Since'] = meta['Last-Modified']
        try:
            items, period, validators = fetcher(key, headers)
            if items is None:
                if not old:
                    raise ValueError('304 without cached ranking')
                return key, old, {**status, **info, 'state': 'fresh', 'attemptedAt': stamp}, {**meta, 'checkedAt': stamp}
            return key, items, {**info, 'state': 'fresh', 'updatedAt': stamp, 'attemptedAt': stamp, 'period': period}, {**validators, 'checkedAt': stamp, 'linkSchema':2}
        except (requests.RequestException, ValueError, TypeError, KeyError):
            cached = old if age_hours(status.get('updatedAt'), now) <= 14 * 24 else []
            return key, cached, {**status, **info, 'state': 'cached' if cached else 'unavailable',
                                  'updatedAt': status.get('updatedAt', '') if cached else '', 'attemptedAt': stamp}, meta

    with ThreadPoolExecutor(max_workers=3) as pool:
        for key, items, status, meta in pool.map(collect, LISTS):
            payload[key], statuses[key], metadata[key] = items, status, meta
    return {**payload, 'netflixMeta': metadata}, statuses

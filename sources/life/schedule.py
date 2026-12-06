"""Bounded calendar episode snapshot; cached by provider/date, never polled by UI."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Lock
from time import monotonic, sleep
import re

import requests
from bs4 import BeautifulSoup
from sources.life.catalog import clean, image_url, public_url
from sources.life.netflix import age_hours

BJT = timezone(timedelta(hours=8))
KST = timezone(timedelta(hours=9))
PROVIDERS = ('KR', 'US', 'Netflix', 'MBC', 'CN')
MAX_ENTRIES = 1500
CALENDAR_FIELDS = ('id', 'name', 'startsAt', 'timeKnown', 'region', 'network', 'url', 'source', 'cacheKey', 'slot')


def slot_name(days):
    days = set(days or [])
    if days == {'Monday', 'Tuesday'}:
        return '月火剧'
    if days == {'Wednesday', 'Thursday'}:
        return '水木剧'
    if days == {'Friday', 'Saturday'}:
        return '金土剧'
    if days == {'Saturday', 'Sunday'}:
        return '周末剧'
    if days and days <= {'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'} and len(days) >= 4:
        return '日日剧'
    return ''


def parse_tvmaze(rows, provider):
    result = []
    for episode in rows if isinstance(rows, list) else []:
        show = episode.get('show') or (episode.get('_embedded') or {}).get('show') or {}
        if show.get('type') != 'Scripted' or not show.get('name'):
            continue
        if provider == 'CN' and show.get('language') not in ('Chinese', 'Mandarin', 'Cantonese'):
            continue
        network = show.get('network') or show.get('webChannel') or {}
        if provider == 'Netflix' and network.get('name') != 'Netflix':
            continue
        # A dated episode with no published airtime is not assigned an invented time.
        try:
            starts = datetime.fromisoformat(str(episode.get('airstamp')).replace('Z', '+00:00'))
            if starts.tzinfo is None:
                continue
        except (ValueError, TypeError):
            continue
        time_known = bool(episode.get('airtime'))
        if not time_known:
            try:
                date = datetime.strptime(str(episode.get('airdate')), '%Y-%m-%d').date().isoformat()
            except ValueError:
                continue
        season, number = episode.get('season'), episode.get('number')
        episode_label = f'S{season} E{number}' if season and number else clean(episode.get('name'), 80)
        summary = episode.get('summary') or show.get('summary') or ''
        result.append({
            'id': f'tvmaze:{episode.get("id")}', 'name': clean(show.get('name')),
            'startsAt': starts.astimezone(BJT).isoformat(timespec='minutes') if time_known else date,
            'timeKnown': time_known,
            'region': provider, 'network': clean(network.get('name'), 40),
            'episode': episode_label, 'episodeNumber': number, 'season': season,
            'slot': slot_name((show.get('schedule') or {}).get('days')),
            'image': image_url((show.get('image') or {}).get('medium') or (episode.get('image') or {}).get('medium')),
            'intro': clean(BeautifulSoup(summary, 'html.parser').get_text(' ', strip=True), 1200),
            'genres': ' / '.join(show.get('genres') or [])[:120],
            'url': public_url(show.get('url')), 'source': 'tvmaze',
        })
    return result


def parse_mbc(rows, date):
    result = []
    for programme in rows if isinstance(rows, list) else []:
        title = str(programme.get('Title') or '')
        # Category 1 is drama in MBC's published schedule; exclude explicit reruns.
        if str(programme.get('SubCategoryID')) != '1' or '드라마' not in title or re.search(r'\(재|재방송', title):
            continue
        day = str(programme.get('ScheduleDay') or '')
        time = str(programme.get('StartTime') or '')
        if day != date or not re.fullmatch(r'\d{4}', time):
            continue
        try:
            starts = datetime.strptime(day, '%Y%m%d').replace(tzinfo=KST) + timedelta(hours=int(time[:2]), minutes=int(time[2:]))
        except ValueError:
            continue
        episode = re.search(r'\((\d+)\)', title)
        slot = next((value for prefix, value in [('월화', '月火剧'), ('수목', '水木剧'), ('금토', '金土剧'), ('일일', '日日剧'), ('주말', '周末剧')] if prefix in title), '')
        name = re.sub(r'^(?:월화|수목|금토|일일|주말)?\s*드라마\s*', '', title)
        name = re.sub(r'\([^)]*\)', '', name).strip()
        if not name:
            continue
        result.append({
            'id': f'mbc:{day}:{time}', 'name': clean(name), 'startsAt': starts.astimezone(BJT).isoformat(timespec='minutes'),
            'region': 'KR', 'network': 'MBC', 'slot': slot, 'episode': f'第 {episode.group(1)} 集' if episode else '',
            'image': image_url(programme.get('Photo')), 'intro': clean(programme.get('SubTitle'), 800),
            'url': public_url(programme.get('HomepageURL')) or 'https://schedule.imbc.com/', 'source': 'mbc',
        })
    return result


_pace_lock = Lock()
_last_request = 0.0


def fetch_day(provider, date):
    global _last_request
    # Below TVmaze's documented 20 requests / 10 seconds, including worker threads.
    with _pace_lock:
        sleep(max(0, .6 - (monotonic() - _last_request)))
        _last_request = monotonic()
    if provider == 'MBC':
        url = 'https://control.imbc.com/Schedule/TV'
        params = {'sDate': date.replace('-', ''), 'sType': 'ALL'}
    else:
        url = 'https://api.tvmaze.com/schedule/web' if provider == 'Netflix' else 'https://api.tvmaze.com/schedule'
        params = {'country': '' if provider == 'Netflix' else provider, 'date': date}
    response = requests.get(url, params=params, headers={'User-Agent': 'SciDashboard/1.0', 'Referer': 'https://schedule.imbc.com/'}, timeout=8)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list):
        raise ValueError('Unexpected programme schedule')
    return parse_mbc(data, date.replace('-', '')) if provider == 'MBC' else parse_tvmaze(data, provider)


def collect_schedule(previous, *, fetcher=fetch_day, now=None):
    now = now or datetime.now(timezone.utc)
    start = now.astimezone(BJT).date()
    dates = [(start + timedelta(days=offset)).isoformat() for offset in range(7)]
    month_start = start.replace(day=1)
    next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    # Include the Monday preceding this month so the first week stays complete.
    range_start = month_start - timedelta(days=month_start.weekday())
    range_end = max(next_month - timedelta(days=1), start - timedelta(days=start.weekday()) + timedelta(days=34))
    calendar_dates = [(range_start + timedelta(days=offset)).isoformat() for offset in range((range_end - range_start).days + 1)]
    tasks = [(provider, date) for provider in PROVIDERS for date in ([(range_start - timedelta(days=1)).isoformat()] + calendar_dates if provider == 'US' else calendar_dates)]
    old = previous.get('tvSchedule') or {}
    old_entries = old.get('entries') or []
    old_meta = old.get('days') or {}
    stamp = now.isoformat(timespec='seconds')

    def collect(task):
        provider, date = task
        key = f'{provider}:{date}'
        meta = old_meta.get(key) or {}
        cached = [item for item in old_entries if item.get('cacheKey') == key]
        near = (start - timedelta(days=1) if provider == 'US' else start).isoformat() <= date <= dates[-1]
        ttl = 20 if near else 7 * 24
        if old.get('version') in (2, 3) and meta.get('state') == 'fresh' and age_hours(meta.get('updatedAt'), now) < ttl:
            return key, cached, meta
        try:
            items = fetcher(provider, date)
            return key, [{**{field: item[field] for field in CALENDAR_FIELDS if field in item}, 'cacheKey': key} for item in items], {'state': 'fresh', 'updatedAt': stamp, 'attemptedAt': stamp}
        except (requests.RequestException, ValueError, TypeError, KeyError):
            valid = age_hours(meta.get('updatedAt'), now) <= (72 if near else 14 * 24)
            return key, cached if valid else [], {**meta, 'state': 'cached' if valid else 'unavailable', 'attemptedAt': stamp}

    # Retain at most the previous month's already-collected calendar, without refetching it.
    retained_keys = {key for key in old_meta if (month_start - timedelta(days=32)).isoformat() <= key.split(':')[-1] < range_start.isoformat()}
    entries = [{field: item[field] for field in CALENDAR_FIELDS if field in item} for item in old_entries if item.get('cacheKey') in retained_keys]
    days = {key: old_meta[key] for key in retained_keys}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for key, items, meta in pool.map(collect, tasks):
            entries.extend({field: item[field] for field in CALENDAR_FIELDS if field in item} for item in items)
            days[key] = meta
    # Official MBC data wins when the same network/time appears in the secondary feed.
    official_times = {item['startsAt'] for item in entries if item.get('source') == 'mbc'}
    seen, result = set(), []
    for item in sorted(entries, key=lambda item: (item['startsAt'], item['name'])):
        if item.get('network') == 'MBC' and item.get('source') == 'tvmaze' and item['startsAt'] in official_times:
            continue
        identity = item['id']
        if identity not in seen:
            seen.add(identity)
            result.append(item)
    # Keep episode records for daily caches; the UI groups streaming season drops.
    if len(result) > MAX_ENTRIES:
        # Keep the current week and upcoming dates before older cached history.
        result.sort(key=lambda item: (
            0 if item['startsAt'][:10] in dates else 1 if start.isoformat() <= item['startsAt'][:10] <= range_end.isoformat()
            else 2 if item['startsAt'][:10] >= range_start.isoformat() else 3,
            item['startsAt'], item['name']))
        for item in result[MAX_ENTRIES:]:
            days[item['cacheKey']]['state'] = 'cached'
    result = sorted(result[:MAX_ENTRIES], key=lambda item: (item['startsAt'], item['name']))
    current_days = [days[f'{provider}:{date}'] for provider, date in tasks]
    states = [meta.get('state') for meta in current_days]
    state = 'fresh' if all(value == 'fresh' for value in states) else 'cached' if result else 'unavailable'
    updated = max((meta['updatedAt'] for meta in current_days if meta.get('updatedAt')), default='')
    info = {'source': 'tvmaze-mbc', 'sourceLabel': 'TVmaze · CC BY-SA / MBC 官方',
            'sourceUrl': 'https://www.tvmaze.com/', 'state': state, 'updatedAt': updated,
            'attemptedAt': stamp, 'period': f'{month_start:%Y年%m月} · 已公布排期'}
    cn_days = [days[f'CN:{date}'] for date in calendar_dates]
    cn_info = {'source': 'tvmaze-cn', 'sourceLabel': 'TVmaze · 国产剧已公布排期 · CC BY-SA',
               'sourceUrl': 'https://www.tvmaze.com/schedule?country=CN',
               'state': 'fresh' if all(day.get('state') == 'fresh' for day in cn_days) else 'cached' if any(item.get('region') == 'CN' for item in result) else 'unavailable',
               'updatedAt': max((day['updatedAt'] for day in cn_days if day.get('updatedAt')), default=''), 'attemptedAt': stamp}
    return {'version': 3, 'dates': dates, 'calendarRange': [range_start.isoformat(), range_end.isoformat()], 'entries': result, 'days': days, 'timezone': 'Asia/Shanghai',
            'sources': {'CN': cn_info}, 'truncated': len(entries) > MAX_ENTRIES}, info

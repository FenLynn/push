"""Parse the public ShowStart listing without executing its hydration JavaScript."""
import re
import json
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup
from sources.life.catalog import image_url

BJT = timezone(timedelta(hours=8))


def event_time(value):
    match = re.search(r'(\d{4})[/-](\d{1,2})[/-](\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?', str(value or ''))
    if not match:
        return None
    try:
        year, month, day, hour, minute = match.groups()
        return datetime(int(year), int(month), int(day), int(hour or 0), int(minute or 0), tzinfo=BJT)
    except ValueError:
        return None


def parse_showstart_page(html, city):
    soup = BeautifulSoup(html, 'html.parser')
    rows = soup.select('a.show-item[href]')
    events = []
    seen = set()
    # Posters are literal JSON strings in Nuxt listData. Read data, never execute JS.
    posters = {}
    for match in re.finditer(r'\{id:(\d+),title:(?:"(?:\\.|[^"\\])*"|\w+),poster:("(?:\\.|[^"\\])*")', html):
        try:
            posters[match.group(1)] = image_url(json.loads(match.group(2)))
        except (ValueError, TypeError):
            continue
    for row in rows:
        match = re.fullmatch(r'/event/(\d+)', row.get('href', ''))
        if not match or match.group(1) in seen:
            continue
        def text(selector):
            node = row.select_one(selector)
            return node.get_text(' ', strip=True) if node else ''
        title = text('.title')[:180]
        raw_time = re.sub(r'^时间\s*[:：]\s*', '', text('.time'))
        if not title or not event_time(raw_time):
            continue
        seen.add(match.group(1))
        price = re.sub(r'^价格\s*[:：]\s*', '', text('.price')).replace('¥', '').replace('￥', '')
        venue = re.sub(r'^\[[^]]+\]', '', text('.addr')).strip()[:120]
        events.append({
            'title': title, 'time': raw_time, 'raw_time': raw_time,
            'price': price or '以来源页面为准', 'venue': city, 'site': venue,
            'link': f'https://www.showstart.com/event/{match.group(1)}',
            'img': posters.get(match.group(1), ''), 'artist': re.sub(r'^艺人\s*[:：]\s*', '', text('.artist'))[:180], 'is_today': False,
        })
    # Distinguish an understood empty result from an error / changed layout.
    recognized = bool(events) or bool(soup.select('.empty-box, .el-empty'))
    return events, recognized

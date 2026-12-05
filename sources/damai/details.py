"""Read a few upcoming event descriptions, reusing the prior KV snapshot."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import requests
from bs4 import BeautifulSoup
from sources.life.catalog import clean
from sources.life.details import age


def enrich_events(events, previous, budget=12, fetcher=None):
    now = datetime.now(timezone.utc); stamp = now.strftime('%Y-%m-%dT%H:%M:%SZ')
    old = {str(item.get('id')): item for item in previous if isinstance(item, dict)}
    for item in events:
        for field in ('intro', 'detailUpdatedAt', 'detailAttemptedAt'):
            if not item.get(field) and old.get(str(item.get('id')), {}).get(field):
                item[field] = old[str(item['id'])][field]
    pending = [item for item in events if str(item.get('id', '')).isdigit()
               and age(item.get('detailUpdatedAt'), now) >= 14 * 86400
               and age(item.get('detailAttemptedAt'), now) >= 86400][:budget]
    def fetch(item):
        if fetcher:
            return fetcher(item)
        try:
            response = requests.get(f"https://www.showstart.com/event/{item['id']}",
                                    headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
            response.raise_for_status(); response.encoding = 'utf-8'
            node = BeautifulSoup(response.text, 'html.parser').select_one('.show-detail .content')
            return clean(node.get_text(' ', strip=True), 1100) if node else ''
        except requests.RequestException:
            return ''
    with ThreadPoolExecutor(max_workers=3) as pool:
        for item, intro in zip(pending, pool.map(fetch, pending)):
            item['detailAttemptedAt'] = stamp
            if intro:
                item['intro'] = intro; item['detailUpdatedAt'] = stamp
    return events

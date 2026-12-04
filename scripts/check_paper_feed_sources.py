"""Public source reads only: no .env, D1/KV clients or delivery imports.

IRLA may use its fixed anonymous POST current-issue read query.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feedparser
from core.paper_feed_sources import fetch_supported_feed, _body
import requests

TARGETS = {'ieee journal of quantum electronics', 'ieee photonics journal',
           'ieee photonics technology letters', '曾令发', '李峰云', '陶汝茂', '黄良金',
           'micromachines', 'photonics', '物理学报', '红外与激光工程'}


def main():
    now = datetime.now(timezone.utc)
    feeds = json.loads((Path(__file__).resolve().parents[1] / 'config/feeds.json').read_text(encoding='utf-8'))
    results = []
    for item in feeds:
        if item['title'] not in TARGETS:
            continue
        try:
            parsed = fetch_supported_feed(item['url'], retention_days=7, now=now)
            if parsed is None:
                parsed = feedparser.parse(_body(item['url'], get=requests.get, accept='application/rss+xml, application/xml'))
                if not parsed.get('version') or not parsed.entries:
                    raise ValueError('invalid/empty official IEEE feed')
            dates = [datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
                     for entry in parsed.entries if entry.get('published_parsed')]
            audit = parsed.get('source_audit', {'adapter': 'publisher-rss'})
            results.append({'feed': item['title'], 'status': 'partial' if audit.get('partial') else 'ok',
                            'entries': len(parsed.entries), 'recentEntries': sum(now-timedelta(days=7) <= date <= now for date in dates),
                            'latestPublication': max(dates).isoformat() if dates else None, 'source': audit})
        except Exception as error:
            results.append({'feed': item['title'], 'status': 'error', 'error': type(error).__name__ + ': ' + str(error)[:140]})
    print(json.dumps({'observedAt': now.isoformat(), 'readOnly': True, 'sources': results}, ensure_ascii=False, indent=2))
    if len(results) != len(TARGETS) or any(item['status'] == 'error' for item in results if item['feed'] != '物理学报'):
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

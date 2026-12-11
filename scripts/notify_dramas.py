"""Track TV's KV drama subscriptions; baseline first, then deduplicated episodes.

Catalogs, progress and tracking state stay in KV. Notification receipts reuse
Push's existing atomic delivery ledger; no new database or schedule is created.
"""
from __future__ import annotations

import argparse
import html
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlparse
import uuid

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import ContentType, Message
from core.kv_client import CloudflareKVClient
from core.notification_delivery import EventLedger, deliver_events, now_bjt, recipient_scope
from core.runtime_env import load_runtime_env

PREFIX = 'tv:drama:v1:'
TRACKING = 'tv:drama:tracking:v1:'
SOURCE_API = 'https://tv-eq1.pages.dev/api/drama-source'
ID = re.compile(r'[a-zA-Z0-9_-]{4,64}\Z')


def numbers(value):
    if (not isinstance(value, list) or len(value) > 1000
            or any(type(n) is not int or not 1 <= n <= 3000 for n in value)):
        raise ValueError('Invalid episode list')
    return sorted(set(value))


def source_url(value):
    if not isinstance(value, str) or len(value) > 1400:
        raise ValueError('Invalid source')
    url = urlparse(value)
    if url.scheme != 'https' or url.username or url.password or url.port or url.query or url.fragment:
        raise ValueError('Invalid source')
    if (url.netloc == 'www.iyfn.cc' and re.fullmatch(r'/vod/\d{3,14}/?', url.path)
            or url.netloc == 'hanjudada.com' and re.fullmatch(r'/hanju/\d{1,12}\.html', url.path)):
        return value
    raise ValueError('Unsupported source')


def catalog(show):
    return f'{show["season"]}:{show.get("year", 0)}'


def validate_show(show):
    if (not isinstance(show, dict) or show.get('schemaVersion') != 1
            or not ID.fullmatch(str(show.get('id', ''))) or not ID.fullmatch(str(show.get('trackingEpoch', '')))
            or not isinstance(show.get('name'), str) or not 1 <= len(show['name']) <= 100
            or type(show.get('season')) is not int or not 1 <= show['season'] <= 99
            or type(show.get('year')) is not int or show['year'] != 0 and not 1900 <= show['year'] <= 2100
            or type(show.get('active')) is not bool or type(show.get('following')) is not bool
            or not isinstance(show.get('sources'), list) or not 1 <= len(show['sources']) <= 12):
        raise ValueError('Invalid drama subscription')
    return show


class DramaStore:
    def __init__(self, client=None):
        self.kv = client or CloudflareKVClient(direct=True)
        if not self.kv.enabled:
            raise RuntimeError('KV configuration unavailable')

    def read(self, key, *, missing=False):
        result = self.kv.get(key)
        if missing and not result.get('success') and result.get('error') == 'not found':
            return None
        if not result.get('success'):
            raise RuntimeError('KV read failed')
        value = json.loads(result['value'])
        if not isinstance(value, dict):
            raise ValueError('Invalid KV record')
        return value

    def write(self, key, value):
        if not self.kv.put(key, json.dumps(value, ensure_ascii=False)).get('success'):
            raise RuntimeError('KV write failed')
        # KV reads are eventually consistent and may return the previous value
        # for up to a minute. The authenticated successful PUT is the durable
        # receipt; external sends additionally use the existing atomic ledger.

    def shows(self):
        prefix, keys, cursor, cursors = PREFIX + 'show:', [], None, set()
        while True:
            response = self.kv.transport.get(
                f'{self.kv.API_BASE}/accounts/{self.kv.account_id}/storage/kv/namespaces/{self.kv.namespace_id}/keys',
                headers={'Authorization': 'Bearer ' + self.kv.api_token},
                params={'prefix': prefix, 'limit': 1000, **({'cursor': cursor} if cursor else {})},
                timeout=self.kv.timeout_seconds, proxies={'http': None, 'https': None})
            body = response.json()
            if response.status_code != 200 or body.get('success') is not True or not isinstance(body.get('result'), list):
                raise RuntimeError('KV registry unavailable')
            for entry in body['result']:
                key = entry.get('name', '')
                if not key.startswith(prefix) or not ID.fullmatch(key[len(prefix):]):
                    raise ValueError('Invalid registry key')
                keys.append(key)
            if len(keys) > 150:
                raise ValueError('Registry too large')
            cursor = (body.get('result_info') or {}).get('cursor')
            if not cursor:
                break
            if not isinstance(cursor, str) or cursor in cursors:
                raise ValueError('Incomplete registry')
            cursors.add(cursor)
        result = []
        for key in dict.fromkeys(keys):
            show = validate_show(self.read(key))
            if key != prefix + show['id']:
                raise ValueError('Registry identity mismatch')
            if show['active'] and show['following']:
                result.append(show)
        if len(result) > 50:
            raise ValueError('Subscription limit exceeded')
        return result

    def current(self, show):
        value = validate_show(self.read(PREFIX + 'show:' + show['id']))
        return value['active'] and value['following'] and value['trackingEpoch'] == show['trackingEpoch']

    def state_key(self, show):
        return TRACKING + show['id'] + ':' + show['trackingEpoch']

    def state(self, show):
        value = self.read(self.state_key(show), missing=True)
        if value is not None:
            if (value.get('schemaVersion') != 1 or value.get('id') != show['id']
                    or value.get('trackingEpoch') != show['trackingEpoch'] or value.get('catalog') != catalog(show)
                    or type(value.get('floor')) is not int or not 1 <= value['floor'] <= 3000
                    or not isinstance(value.get('pending'), dict) or len(value['pending']) > 1000):
                raise ValueError('Invalid tracking baseline')
            numbers(value.get('seen'))
            for episode, day in value['pending'].items():
                if not re.fullmatch(r'[1-9]\d{0,3}', episode) or int(episode) > 3000 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
                    raise ValueError('Invalid pending episode')
        return value

    def save(self, show, state):
        self.write(self.state_key(show), state)


def collect(show, store, now, fetcher=None):
    session = fetcher or requests.Session()
    if fetcher is None:
        session.trust_env = False
    old = store.read(PREFIX + 'feed:' + show['id'], missing=True)
    if old and old.get('catalog') != catalog(show):
        old = None
    sources, good = [], 0
    urls = []
    for source in show['sources']:
        try:
            url = source_url(source.get('url'))
            if url not in urls:
                urls.append(url)
        except ValueError:
            continue  # Stored netdisk/resource links are never fetched.
    for url in urls[:3]:
        previous = next((s for s in (old or {}).get('sources', []) if s.get('url') == url), {})
        try:
            response = session.get(SOURCE_API, params={'url': url}, timeout=22, allow_redirects=False)
            data = response.json()
            found = numbers(data.get('episodes'))
            if (response.status_code != 200 or data.get('schemaVersion') != 1 or not found
                    or data.get('url', '').rstrip('/') != url.rstrip('/')
                    or type(data.get('checkedAt')) is not int
                    or not int(now.timestamp() * 1000) - 86400000 <= data['checkedAt'] <= int(now.timestamp() * 1000) + 300000):
                raise ValueError('Invalid collection')
            sources.append({**data, 'error': False, 'lastSuccess': data['checkedAt']})
            good += 1
        except (requests.RequestException, ValueError, TypeError, KeyError):
            sources.append({**previous, 'url': url, 'episodes': numbers(previous.get('episodes', [])),
                            'checkedAt': int(now.timestamp() * 1000), 'lastSuccess': previous.get('lastSuccess', 0), 'error': True})
    if not good:
        raise RuntimeError('All sources unavailable; existing catalog retained')
    episodes = numbers(sorted(set((old or {}).get('episodes', [])).union(*(s['episodes'] for s in sources))))
    feed = dict(schemaVersion=1, id=show['id'], catalog=catalog(show), episodes=episodes,
                sources=sources, updatedAt=int(now.timestamp() * 1000), revision=str(uuid.uuid4()), mutationId=str(uuid.uuid4()))
    store.write(PREFIX + 'feed:' + show['id'], feed)
    return episodes


def message_for(show, events):
    episodes = '、'.join(str(event['episode']) for event in events)
    lines = [f'<p>{html.escape(show["name"])} · 更新第 {episodes} 集</p>']
    for source in show['sources']:
        url = source.get('url', '')
        parsed = urlparse(url)
        if parsed.scheme != 'https' or parsed.username or parsed.password:
            continue
        lines.append(f'<p><a href="{html.escape(url, quote=True)}">{html.escape(source.get("name") or "资源入口")}</a></p>')
    return Message(title=f'追剧更新 · {show["name"]}', content=''.join(lines), type=ContentType.HTML, tags=['drama'])


def track(shows, store, loader, channel=None, *, baseline_only=False, ledger=None, clock=now_bjt, sleep=time.sleep):
    summary = dict(shows=len(shows), baselines=0, newObserved=0, delivered=0, failures=0, skipped=0)
    for show in shows:
        stage = 'subscription'
        try:
            now = clock()
            if not store.current(show):
                summary['skipped'] += 1
                continue
            stage = 'collection'
            observed = numbers(loader(show, now))
            if not observed:
                raise ValueError('No validated episodes')
            stage = 'baseline-read'
            state = store.state(show)
            if state is None:
                # Persist the cutoff once, before any event records. Later imports
                # below this number always remain historical, including gaps.
                state = dict(schemaVersion=1, id=show['id'], trackingEpoch=show['trackingEpoch'], catalog=catalog(show),
                             floor=max(observed), seen=observed, pending={}, baselineAt=int(now.timestamp() * 1000))
                stage = 'baseline-write'
                store.save(show, state)
                summary['baselines'] += 1
                continue
            day = now.date().isoformat()
            pending = {key: value for key, value in state['pending'].items() if value == day}
            seen = set(numbers(state['seen']))
            added = [n for n in observed if n > state['floor'] and n not in seen]
            pending.update({str(n): day for n in added})
            state.update(seen=numbers(sorted(seen.union(observed))), pending=pending)
            stage = 'candidate-write'
            store.save(show, state)
            summary['newObserved'] += len(added)
            if baseline_only or not pending:
                continue
            stage = 'delivery'
            ledger = ledger or EventLedger()
            channel_value = channel() if callable(channel) else channel
            if channel_value is None:
                raise RuntimeError('Notification configuration unavailable')
            episodes = sorted(map(int, pending))
            for offset in range(0, len(episodes), 5):
                if not store.current(show):
                    summary['skipped'] += 1
                    break
                page = episodes[offset:offset + 5]
                events = [dict(key=f'{show["id"]}:{catalog(show)}:{n}', episode=n) for n in page]
                deliver_events(channel_value, events, lambda values: message_for(show, values),
                               scope=recipient_scope(channel_value, 'drama'), ledger=ledger,
                               clock=clock, sleep=sleep, delivery_day=day)
                for n in page:
                    state['pending'].pop(str(n), None)
                # Confirm every accepted page before continuing. An atomic Push
                # receipt also prevents resend if this KV acknowledgement fails.
                store.save(show, state)
                summary['delivered'] += len(page)
        except (RuntimeError, ValueError, OSError, KeyError, TypeError) as error:
            summary['failures'] += 1
            details = {'stage': stage, 'kind': type(error).__name__}
            allowed = {'KV read failed', 'KV write failed', 'KV write not confirmed', 'All sources unavailable; existing catalog retained', 'Invalid collection'}
            if str(error) in allowed:
                details['reason'] = str(error)
            summary.setdefault('errors', []).append(details)
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline-only', action='store_true', help='Collect and establish baselines; never send')
    parser.add_argument('--audit-only', action='store_true', help='Read existing state only; no collection or writes')
    args = parser.parse_args()
    load_runtime_env()
    try:
        store = DramaStore()
        shows = store.shows()
        if args.audit_only:
            print(json.dumps({'auditOnly': True, 'shows': [dict(id=s['id'], state=store.state(s)) for s in shows]}, ensure_ascii=False))
            return 0
        def channel():
            from channels.pushplus import PushPlusChannel
            return PushPlusChannel(topic=os.getenv('BILIBILI_NOTIFY_TOPIC', 'me'))
        result = track(shows, store, lambda show, now: collect(show, store, now), channel,
                       baseline_only=args.baseline_only)
        print('DRAMA_TRACKING=' + json.dumps(result))
        return int(result['failures'] > 0)
    except Exception:
        print('DRAMA_TRACKING: collection/configuration unavailable; existing data retained, notification suppressed.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

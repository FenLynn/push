"""Public macro archive stored exclusively in Workers KV; no SQL/D1 dependency.

One serialized writer publishes immutable releases and year shards before a small
manifest. No TTL and no destructive pruning. Old shard revisions remain readable.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import math
import re
import time

KEY = 'dashboard:macro-core:v1'
PREFIX = 'macro:core:v1'
GROUPS = {'policyfunds', 'creditstructure', 'industryprofit', 'fxflows',
          'pmistructure', 'coreprices', 'householdincome', 'capacity', 'materialprices',
          'foodprices', 'globalenergy', 'globalmetals', 'globalagri', 'globalfertilizer',
          'energyphysical', 'dollarfunding', 'reporates', 'usrealrates', 'pig',
          'shibor', 'bond', 'crossborder', 'forex', 'sugar', 'commodityindex',
          'energyindex', 'commodity', 'sox', 'margin', 'marketpe', 'marketreview'}


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


class ArchiveConflict(RuntimeError):
    def __init__(self, current):
        super().__init__('Archive changed concurrently; rebase required instead of overwriting')
        self.current = current


class MemoryKV:
    enabled = True

    def __init__(self):
        self.values, self.writes = {}, []

    def get(self, key):
        return {'success': True, 'value': self.values[key]} if key in self.values else {'success': False, 'error': 'not found'}

    def put(self, key, value):
        self.values[key] = value
        self.writes.append(key)
        return {'success': True}


class MacroKVArchive:
    key = KEY
    prefix = PREFIX
    groups = GROUPS
    domain = 'finance'

    def __init__(self, kv, now=None):
        if not kv.enabled:
            raise RuntimeError('KV credentials are required; no database fallback')
        self.kv, self.now = kv, now or utc_now()
        if getattr(kv,'finance_remote',False):
            from core.finance_runtime import LiveView
            self.kv = LiveView(kv,self.key,self.now)
        self.original = self.read(self.key) or {'version': 1, 'storage': 'kv', 'parts': {}, 'series': [], 'documents': {}, 'sources': {}}
        if self.original.get('version') != 1:
            raise ValueError('Unsupported macro KV manifest; refusing overwrite')
        self.manifest = copy.deepcopy(self.original)
        self.shards, self.pending = {}, {}
        self.changed, self.versions = 0, 0
        self.releases, self.status_updates = [], {}

    def read(self, key):
        result = self.request('get', key)
        if not result.get('success'):
            if result.get('error') == 'not found':
                return None
            raise RuntimeError('KV read failed; existing archive not replaced')
        value = json.loads(result['value'])
        if not isinstance(value, dict):
            raise ValueError('Invalid KV archive object')
        return value

    def request(self, method, *args):
        for attempt in range(3):
            result = getattr(self.kv, method)(*args)
            if result.get('success') or result.get('error') == 'not found':
                return result
            if 'free usage limit' in str(result.get('error', '')).lower():
                break  # A daily quota cannot recover through immediate retries.
            if str(result.get('error', '')).startswith(('HTTP 401', 'HTTP 403')):
                break
            if attempt < 2:
                time.sleep(attempt + 1)
        return result

    def shard(self, group, year):
        part = f'{group}:{year}'
        if part not in self.shards:
            ref = self.manifest['parts'].get(part)
            value = self.read(ref['key']) if ref else None
            if ref and (not value or digest(value) != ref['hash']):
                raise RuntimeError('Missing/corrupt year shard; refusing incomplete rewrite')
            self.shards[part] = value or {'version': 1, 'group': group, 'year': year, 'series': {}}
        return self.shards[part]

    def should_replace(self, old, record, release):
        if old and release['group'] == 'reporates' and record['metric'] in ('dr001', 'dr007'):
            # The quote endpoint can repeat the previous trading day's last
            # observation after the daily weighted rate has already arrived.
            incoming_live = record.get('observationStatus') == 'intraday'
            current_live = old.get('observationStatus') == 'intraday'
            if incoming_live != current_live:
                return not incoming_live
            if incoming_live and old.get('observedAt') and record.get('observedAt'):
                return dt.datetime.fromisoformat(record['observedAt']) >= dt.datetime.fromisoformat(old['observedAt'])
        published = record.get('publishedAt') or record.get('publishedDate') or release.get('publishedAt') or release.get('publishedDate') or ''
        return not old or (old.get('publishedAt') or old.get('publishedDate') or '') <= published

    def ingest(self, release):
        group = release['group']
        if group not in self.groups or not release.get('records'):
            raise ValueError('Invalid/empty official release')
        prepared, seen = [], set()
        for record in release['records']:
            date = dt.date.fromisoformat(record['date']).isoformat()
            value = record['value']
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
                raise ValueError('Missing/nonfinite observations cannot become zero')
            if not re.fullmatch(r'[a-z][a-z0-9_]{1,70}', record['metric']):
                raise ValueError('Invalid metric identifier')
            identity = (date, record['metric'])
            if identity in seen:
                raise ValueError('Duplicate observations in one release')
            seen.add(identity)
            sid = f"{self.domain}.kvcore.{group}.{record['metric']}"
            if hasattr(self.kv, 'book'):
                from core.finance_codec import ALIAS, PE
                if sid in ALIAS or sid in PE:
                    continue
                if group=='margin' and date in self.kv.book.rows.get('finance.fundflow.all.'+record['metric'],{}):
                    continue
            prepared.append((record, date, sid))
        if not prepared:
            return
        doc_id = self.document_id(release)
        # Parser schema changes also create an auditable new version.
        fields = ('group','url','publishedAt','publishedDate','records','schema')
        if not hasattr(self.kv,'book'):
            fields += ('text',)
        fingerprint = digest({k: release.get(k) for k in fields})
        prior_doc = self.manifest['documents'].get(doc_id)
        # V2 may have received a newer revision through a second canonical
        # URL. Its current observations, not a per-URL hash, decide equality.
        if prior_doc and prior_doc['hash'] == fingerprint and not hasattr(self.kv, 'book'):
            if all(date in self.shard(group, date[:4])['series'].get(sid, {}).get('points', {})
                   for _, date, sid in prepared):
                return
            # A source checkpoint alone must not conceal missing observations.
            # Reconcile from the exact verified release, never from estimates.
        checked = []
        for record, date, sid in prepared:
            existing = next((r for r in self.manifest['series'] if r['id'] == sid), None)
            if existing and any(existing[k] != record[k] for k in ('unit', 'frequency')):
                raise ValueError('Unit/frequency changed; requires a new series identifier')
            shard = self.shard(group, date[:4])
            old_row = shard['series'].get(sid)
            if old_row and any(old_row[k] != record[k] for k in ('unit', 'frequency')):
                raise ValueError('Unit/frequency changed; requires a new series identifier')
            checked.append((record, date, sid, shard))
        version_number = (prior_doc.get('versions', 1) if prior_doc else 0) + 1
        # A source may revert A -> B -> A. A version ordinal prevents overwriting
        # the first A document (and prevents a cyclic previousVersion chain).
        key = f'{self.prefix}:release:{doc_id}:v{version_number}:{fingerprint}'
        if hasattr(self.kv, 'book'):
            key = 'evidence:sha256:' + fingerprint
            staged = None
        else:
            staged = self.read(key)
        if staged and (staged.get('hash') != fingerprint or staged.get('group') != group):
            raise ValueError('Immutable staged release identity mismatch')
        first_seen = prior_doc['firstSeenAt'] if prior_doc else staged.get('firstSeenAt', self.now) if staged else self.now
        collected = staged.get('collectedAt', self.now) if staged else self.now
        document = {**release, 'version': 1, 'hash': fingerprint, 'firstSeenAt': first_seen, 'collectedAt': self.now,
                    'previousVersion': prior_doc.get('key') if prior_doc else None,
                    'vintageOrigin': 'first-seen-not-guaranteed-original-release'}
        # Keep the exact parsed body and source URL; never invent historic release times.
        if not staged and not hasattr(self.kv,'book'):
            self.pending[key] = document
        self.manifest['documents'][doc_id] = {'key': key, 'hash': fingerprint, 'group': group, 'url': release['url'],
            'firstSeenAt': first_seen, 'publishedDate': release.get('publishedDate'), 'publishedAt': release.get('publishedAt'),
            'collectedAt': collected, 'versions': version_number}
        before_changes = self.changed
        for record, date, sid, shard in checked:
            value = record['value']
            metadata = {k: record[k] for k in ('metric', 'label', 'unit', 'frequency')}
            row = shard['series'].setdefault(sid, {'id': sid, 'domain': self.domain, 'group': group, **metadata,
                'source': release['source'], 'storage': 'kv', 'quality': record.get('quality', 'official'), 'points': {}})
            old = row['points'].get(date)
            # An older report must not supersede a more recently published revision.
            if not self.should_replace(old, record, release):
                continue
            point = {'date': date, 'value': value, 'quality': record.get('quality', 'official'),
                'publishedAt': record.get('publishedAt', release.get('publishedAt')), 'publishedDate': record.get('publishedDate', release.get('publishedDate')),
                'sourceUrl': record.get('sourceUrl') or release['url'], 'releaseKey': key, 'collectedAt': collected,
                'firstSeenAt': old['firstSeenAt'] if old else first_seen, 'schema': record.get('sourceSchema') or release['schema']}
            for field in ('observedAt', 'observationStatus', 'sourceName'):
                if field in record:
                    point[field] = record[field]
            if old:
                revisions = old.get('revisions', [])
                if hasattr(self.kv,'book'):
                    from core.finance_runtime import same
                    if same({k:v for k,v in old.items() if k!='revisions'},point):
                        continue
                if old['value'] != value or old.get('schema') != point['schema']:
                    point['revisions'] = revisions + [{k: v for k, v in old.items() if k != 'revisions'}]
                elif old.get('sourceUrl') == point['sourceUrl'] and old.get('releaseKey') == key:
                    continue
                elif revisions:
                    point['revisions'] = revisions
            row['points'][date] = point
            self.changed += 1
        if hasattr(self.kv, 'book') and self.changed == before_changes:
            # A different display label, URL alias or rolling request window
            # alone must not create a new document head or advance its clock.
            if prior_doc is None:
                self.manifest['documents'].pop(doc_id)
            else:
                self.manifest['documents'][doc_id] = prior_doc
            return
        self.versions += 1
        self.releases.append(copy.deepcopy(release))

    def document_id(self, release):
        scoped = self.domain != 'finance' or (hasattr(self.kv,'book') and release['schema']=='market-native-recovery-v1')
        return digest({'url':release['url'], **({'group':release['group']} if scoped else {})})[:24]

    def source_status(self, source, error=None):
        previous = self.manifest['sources'].get(source, {})
        self.manifest['sources'][source] = {'checkedAt': self.now, 'lastSuccessAt': previous.get('lastSuccessAt') if error else self.now,
            'status': 'retained' if error else 'ok', 'error': str(error)[:180] if error else None}
        self.status_updates[source] = copy.deepcopy(self.manifest['sources'][source])

    def publish(self):
        # KV has no compare-and-swap/lock. The GitHub concurrency group remains
        # the single-writer boundary. A changed/stale REST read is never ignored:
        # wait, reload and replay original releases against a complete new base.
        # No network source is fetched twice and no failing write is retried here.
        for attempt in range(3):
            try:
                result = self._publish_once()
                result['conflictRetries'] = attempt
                self.original = copy.deepcopy(self.manifest)
                self.pending, self.releases, self.status_updates = {}, [], {}
                return result
            except ArchiveConflict as conflict:
                if attempt == 2:
                    raise
                time.sleep((5, 15)[attempt])
                current = self.read(self.key)
                if current == self.original:
                    continue  # A stale edge read caught up; retain our exact plan.
                if (not current or current.get('version') != 1 or current.get('storage') != 'kv'
                        or not isinstance(current.get('parts'), dict) or not isinstance(current.get('series'), list)):
                    raise RuntimeError('Invalid concurrent manifest; previous snapshot retained') from conflict
                if (current.get('generation', 0) < self.original.get('generation', 0)
                        or current.get('generatedAt', '') < self.original.get('generatedAt', '')):
                    # Never rebase onto an older cached generation, dropping new data.
                    continue
                self._rebase(current)
        raise RuntimeError('KV publication could not converge; previous snapshot retained')

    def _rebase(self, current):
        releases = self.releases[:]
        statuses = {key: copy.deepcopy(value) for key, value in self.manifest['sources'].items()
                    if value != self.original.get('sources', {}).get(key)}
        imports = {key: value for key, value in self.manifest.get('historyImports', {}).items()
                   if self.original.get('historyImports', {}).get(key) != value}
        self.original, self.manifest = copy.deepcopy(current), copy.deepcopy(current)
        self.shards, self.pending, self.releases, self.status_updates = {}, {}, [], {}
        self.changed, self.versions = 0, 0
        for release in releases:
            doc_id = self.document_id(release)
            prior = current.get('documents', {}).get(doc_id)
            incoming_date = release.get('publishedAt') or release.get('publishedDate') or ''
            prior_date = (prior.get('publishedAt') or prior.get('publishedDate') or '') if prior else ''
            # A later writer's version of the same document wins over an older
            # collector snapshot; unrelated documents/years are merged normally.
            if prior and (prior_date > incoming_date or (prior_date == incoming_date
                    and prior.get('collectedAt', '') > self.now)):
                imports.pop(doc_id, None)
                continue
            self.ingest(release)
        for source, status in statuses.items():
            if current.get('sources', {}).get(source, {}).get('checkedAt', '') <= status['checkedAt']:
                self.manifest['sources'][source] = status
                self.status_updates[source] = status
        self.manifest.setdefault('historyImports', {}).update(imports)

    def _publish_once(self):
        latest = {row['id']: row for row in self.manifest['series']}
        for part, shard in self.shards.items():
            checksum = digest(shard)
            key = f'{self.prefix}:year:{part}:{checksum}'
            if self.manifest['parts'].get(part, {}).get('hash') != checksum:
                self.pending[key] = shard
                self.manifest['parts'][part] = {'key': key, 'hash': checksum, 'group': shard['group'], 'year': shard['year']}
        # Rebuild latest/previous across loaded and unchanged year shards.
        changed_ids = {sid for shard in self.shards.values() for sid in shard['series']}
        for sid in changed_ids:
            group = sid.split('.')[2]
            all_points, meta = {}, None
            for part, ref in self.manifest['parts'].items():
                if ref['group'] != group:
                    continue
                shard = self.shard(ref['group'], ref['year'])
                if shard is None:
                    raise RuntimeError('Cannot publish incomplete history')
                row = shard['series'].get(sid)
                if row:
                    meta = {k: v for k, v in row.items() if k != 'points'}
                    all_points.update(row['points'])
            values = [all_points[d] for d in sorted(all_points)]
            latest[sid] = {**meta, 'firstDate': values[0]['date'] if values else None,
                           'latest': values[-1] if values else None,
                           'previous': values[-2] if len(values) > 1 else None, 'count': len(values)}
            if values and values[-1].get('sourceName'):
                latest[sid].update(source=values[-1]['sourceName'], quality=values[-1]['quality'])
        self.manifest['series'] = sorted(latest.values(), key=lambda row: row['id'])
        self.manifest['generatedAt'] = max(self.now, self.original.get('generatedAt', ''))
        self.manifest['generation'] = self.original.get('generation', 0) + 1
        self.manifest['parentRevision'] = self.original.get('revision')
        self.manifest['revision'] = digest({k: v for k, v in self.manifest.items() if k not in ('revision', 'generatedAt', 'sources')})
        if len(packed(self.manifest).encode()) > 4 * 1024 * 1024:
            raise RuntimeError('Manifest growth requires explicit resharding; no truncation')
        if callable(getattr(self.kv, 'get_many', None)):
            keys = list(self.pending)
            for offset in range(0, len(keys), 10):
                result = self.request('get_many', keys[offset:offset + 10])
                if not result.get('success'):
                    raise RuntimeError('KV staging preflight failed; previous manifest retained')
                for key, raw in result.get('values', {}).items():
                    if raw is None or key not in self.pending:
                        continue
                    if not isinstance(raw, str) or packed(json.loads(raw)) != packed(self.pending[key]):
                        raise RuntimeError('Immutable KV staging collision; refusing overwrite')
                    del self.pending[key]  # Already staged before a quota failure.
        if callable(getattr(self.kv, 'put_many', None)):
            batch, size = [], 0
            for key, value in self.pending.items():
                serialized = packed(value)
                entry_size = len(serialized.encode())
                if batch and (len(batch) >= 25 or size + entry_size > 8 * 1024 * 1024):
                    result = self.request('put_many', batch)
                    if not result.get('success'):
                        raise RuntimeError('KV staging failed; previous manifest retained: ' + str(result.get('error', 'unknown')))
                    batch, size = [], 0
                batch.append((key, serialized)); size += entry_size
            if batch:
                result = self.request('put_many', batch)
                if not result.get('success'):
                    raise RuntimeError('KV staging failed; previous manifest retained: ' + str(result.get('error', 'unknown')))
        else:
            for key, value in self.pending.items():
                result = self.request('put', key, packed(value))
                if not result.get('success'):
                    raise RuntimeError('KV object write failed; previous manifest retained')
        # Concurrency is serialized by the workflow; this detects accidental second writers.
        current = self.read(self.key)
        if current != self.original and not (current is None and not self.original.get('revision')):
            raise ArchiveConflict(current)
        if not self.request('put', self.key, packed(self.manifest)).get('success'):
            raise RuntimeError('KV manifest publication failed')
        return {'storage': 'kv', 'series': len(latest), 'changed': self.changed, 'newReleaseVersions': self.versions,
                'yearParts': len(self.manifest['parts']), 'revision': self.manifest['revision']}

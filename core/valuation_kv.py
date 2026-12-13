"""Lossless, bounded valuation archive. KV only; no legacy database imports.

Closed years are frozen; the current year is split into months. Each object is
gzip-columnar inside a shared source/period key, so a reader inflates one index,
not 127 industries. Only genuine value changes create a new immutable part.
Superseded parts have a seven-day reader grace period, not infinite snapshots.
"""
import base64
import copy
import datetime as dt
import gzip
import hashlib
import json
import math
import re
import time
from pathlib import Path

KEY = 'dashboard:valuation:v1'
PREFIX = 'valuation:history:v1:'
FORMAT = 'valuation-columnar-gzip-v1'
BUDGET_KEY = 'valuation:write-budget:v1'


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()


def encode(value):
    return base64.b64encode(gzip.compress(packed(value).encode(), mtime=0)).decode()


def decode(value):
    raw = gzip.decompress(base64.b64decode(value, validate=True))
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError('Valuation object exceeds archive bounds')
    return json.loads(raw)


class ValuationArchive:
    def __init__(self, kv, now=None):
        self.kv = kv
        self.now = now or dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
        self.year = self.now[:4]
        if getattr(kv,'finance_remote',False):
            from core.finance_runtime import LiveView
            self.kv = LiveView(kv,KEY,self.now)
        self.original = self.read(KEY) or {'version': 1, 'storage': 'kv', 'format': FORMAT,
            'parts': {}, 'objects': {}, 'sources': {}, 'retired': []}
        if self.original.get('format') != FORMAT:
            raise ValueError('Unknown valuation format')
        self.manifest = copy.deepcopy(self.original)
        self.parts = {}
        self.changed = 0
        self.operations = []
        self.replayable = True
        self.replay_floor = self.now

    def read(self, key):
        result = self.kv.get(key)
        if result.get('success'):
            return json.loads(result['value'])
        if result.get('error') == 'not found':
            return None
        raise RuntimeError('Valuation KV read failed; previous archive retained')

    def part(self, source, period):
        identity = source + ':' + period
        if identity not in self.parts:
            ref = self.manifest['parts'].get(identity)
            value = self.read(ref['key']) if ref else None
            if ref and (not value or digest(value) != ref['hash']):
                raise ValueError('Valuation part missing/corrupt; no partial overwrite')
            self.parts[identity] = value or {'version': 1, 'format': FORMAT, 'source': source,
                'period': period, 'objects': {}}
        return self.parts[identity]

    def upsert(self, source, objects, rows):
        rows = list(rows)
        if not re.fullmatch(r'[a-z][a-z0-9_]{1,40}', source):
            raise ValueError('Invalid valuation source')
        prepared = {}
        for row in rows:
            code, date, values = row['code'], row['date'], row['values']
            dt.date.fromisoformat(date)
            if code not in objects or not re.fullmatch(r'[a-z0-9_]{2,40}', code):
                raise ValueError('Unknown valuation object identity')
            meta = {**objects[code], 'code': code, 'sourceId': source}
            if any(v is not None and (isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v)) for v in values.values()):
                raise ValueError('Nonfinite valuation value')
            if set(values) != set(meta['metrics']):
                raise ValueError('Valuation fields changed')
            period = date[:4] if date[:4] < self.year else date[:7]
            bucket = prepared.setdefault((code, period), {'meta': meta, 'rows': {}})
            if date in bucket['rows'] and values != bucket['rows'][date]:
                raise ValueError('Conflicting source observations')
            bucket['rows'][date] = values
        for (code, period), bucket in prepared.items():
            meta = bucket['meta']; identity = source + ':' + code
            old_meta = self.manifest['objects'].get(identity)
            if old_meta and any(old_meta[k] != meta[k] for k in ('frequency', 'metrics', 'kind', 'label')):
                raise ValueError('Definition changed; a new source/object ID is required')
            part = self.part(source, period)
            body = decode(part['objects'][code]) if code in part['objects'] else {'dates': [], 'columns': {k: [] for k in meta['metrics']}, 'revisions': []}
            points = {date: {k: body['columns'][k][i] for k in meta['metrics']} for i, date in enumerate(body['dates'])}
            for date, values in bucket['rows'].items():
                if date in points and points[date] == values:
                    continue
                if date in points:
                    body['revisions'].append({'date': date, 'before': points[date], 'after': values, 'observedAt': self.now})
                points[date] = values
                self.changed += 1
            dates = sorted(points)
            body.update(dates=dates, columns={k: [points[d][k] for d in dates] for k in meta['metrics']})
            part['objects'][code] = encode(body)
            bounds = {**(old_meta or {}).get('bounds', {}), period: {'first': dates[0], 'last': dates[-1],
                'count': len(dates), 'metrics': {k: sum(points[d][k] is not None for d in dates) for k in meta['metrics']}}}
            previous_latest = (old_meta or {}).get('latest', {})
            latest_date = max(previous_latest.get('date', ''), dates[-1])
            latest = {'date': dates[-1], 'values': points[dates[-1]]} if latest_date == dates[-1] else previous_latest
            self.manifest['objects'][identity] = {**meta, 'bounds': bounds, 'latest': latest,
                'firstDate': min(v['first'] for v in bounds.values()), 'lastDate': max(v['last'] for v in bounds.values()),
                'count': sum(v['count'] for v in bounds.values())}
        self.operations.append(('upsert', copy.deepcopy([source, objects, rows])))

    def source_status(self, source, error=None):
        old = self.manifest['sources'].get(source, {})
        self.manifest['sources'][source] = {'checkedAt': self.now, 'lastSuccessAt': old.get('lastSuccessAt') if error else self.now,
            'status': 'retained' if error else 'ok', 'error': str(error)[:180] if error else None}
        self.operations.append(('source_status', [source, str(error) if error else None]))

    def null_dates(self, source, code, metric, before):
        """Read only periods with recorded nulls; never rescan frozen good years.

        Bounds distinguish real observations from explicit session gap markers.
        This is a repair candidate list, not permission to synthesize a value.
        """
        dt.date.fromisoformat(before)
        meta = self.manifest['objects'].get(source + ':' + code)
        if not meta:
            return set()
        if metric not in meta['metrics']:
            raise ValueError('Unknown gap metric for valuation source/object')
        missing = set()
        for period, bounds in meta.get('bounds', {}).items():
            if bounds['first'] >= before or bounds['metrics'].get(metric, 0) >= bounds['count']:
                continue
            part = self.part(source, period)
            if code not in part['objects']:
                raise ValueError('Valuation gap part missing object; previous archive retained')
            body = decode(part['objects'][code])
            missing.update(date for date, value in zip(body['dates'], body['columns'][metric])
                           if date < before and value is None)
        return missing

    def save_staging(self, directory):
        """Temporary CI retry cache, never a second public data backend."""
        path = Path(directory) / 'valuation-pending.json.gz'
        path.parent.mkdir(parents=True, exist_ok=True)
        manifest = copy.deepcopy(self.manifest)
        # publish() may have prepared hash references before a failed write.
        # Retry staging must retain only the published parent's references;
        # loaded bodies below will regenerate every pending immutable key.
        manifest['parts'] = copy.deepcopy(self.original['parts'])
        value = {'format': FORMAT, 'parentRevision': self.original.get('revision'),
                 'manifest': manifest, 'parts': self.parts, 'changed': self.changed,
                 'operations': self.operations if self.replayable else None,
                 'replayFloor': self.replay_floor}
        path.write_bytes(gzip.compress(packed(value).encode(), mtime=0))
        return path

    def restore_staging(self, directory):
        path = Path(directory) / 'valuation-pending.json.gz'
        if not path.exists():
            return False
        value = json.loads(gzip.decompress(path.read_bytes()))
        if value.get('format') != FORMAT or value.get('parentRevision') != self.original.get('revision'):
            return False
        if value['manifest'].get('format') != FORMAT or any(p.get('format') != FORMAT for p in value['parts'].values()):
            raise ValueError('Invalid temporary valuation staging')
        self.manifest, self.parts, self.changed = value['manifest'], value['parts'], value.get('changed', 0)
        self.replayable = isinstance(value.get('operations'), list) and bool(value.get('replayFloor'))
        self.replay_floor = value.get('replayFloor') or self.now
        self.operations = value.get('operations') or []
        return True

    def replace_monthly_snapshot(self, source, objects, rows):
        """A public monthly chart's moving latest point is not a daily archive.

        Reconcile its full verified snapshot instead of accumulating one point
        per collection day and then calling the mixed sample monthly history.
        """
        operation_count = len(self.operations)
        incoming = {code: {r['date'] for r in rows if r['code'] == code} for code in objects}
        for code, meta in objects.items():
            old = self.manifest['objects'].get(source + ':' + code)
            if meta['frequency'] != 'monthly' or not incoming[code]:
                raise ValueError('Expected complete monthly snapshot')
            if old and (min(incoming[code]) > old['firstDate'] or len(incoming[code]) < old['count'] - 3):
                raise ValueError('Monthly history unexpectedly shortened; previous snapshot retained')
        identities = set(self.manifest['parts']) | set(self.parts)
        for identity in identities:
            if not identity.startswith(source + ':'):
                continue
            period = identity.split(':', 1)[1]; part = self.part(source, period)
            for code, dates in incoming.items():
                if code not in part['objects']:
                    continue
                body = decode(part['objects'][code]); keep = [i for i, date in enumerate(body['dates']) if date in dates]
                if len(keep) != len(body['dates']):
                    body['dates'] = [body['dates'][i] for i in keep]
                    body['columns'] = {k: [v[i] for i in keep] for k, v in body['columns'].items()}
                    part['objects'][code] = encode(body)
        self.upsert(source, objects, rows)
        self.operations[operation_count:] = [('replace_monthly_snapshot', copy.deepcopy([source, objects, rows]))]

    def publish_with_conflict_retry(self, write_budget=100, daily_write_budget=150, sleep=None):
        """Replay verified facts once onto an older predecessor's manifest.

        The serialized queue can initially read stale KV. No source is fetched
        again, and a snapshot collected concurrently/later is never overwritten.
        """
        try:
            return self.publish(write_budget, daily_write_budget)
        except RuntimeError as exc:
            if str(exc) != 'Concurrent valuation writer; previous manifest retained':
                raise
        if not self.replayable:
            raise RuntimeError('Legacy valuation staging cannot be safely rebased; previous manifest retained')
        print('Valuation predecessor became visible; retrying KV publication once after 20 seconds using already-verified observations, without source requests.', flush=True)
        (sleep or time.sleep)(20)
        fresh = type(self)(self.kv, now=self.now)
        if fresh.original.get('revision') != self.original.get('revision'):
            published = dt.datetime.fromisoformat(fresh.original.get('generatedAt', ''))
            # A restored cache's older facts do not become newly observed merely
            # because a new process resumed them. Protect the earliest vintage.
            observed = dt.datetime.fromisoformat(self.replay_floor)
            if published.tzinfo is None or observed.tzinfo is None:
                raise ValueError('Valuation replay requires explicit collection time zones')
            if published >= observed:
                raise RuntimeError('Newer/concurrent valuation snapshot; refusing stale observation replay')
        for operation, arguments in self.operations:
            if operation not in ('upsert', 'source_status', 'replace_monthly_snapshot'):
                raise ValueError('Unknown valuation replay operation')
            getattr(fresh, operation)(*arguments)
        fresh.replay_floor = self.replay_floor
        self.__dict__.update(fresh.__dict__)
        result = self.publish(write_budget, daily_write_budget)
        result['publicationConflictRetries'] = 1
        return result

    def compact_closed_years(self):
        groups = {}
        for identity, ref in list(self.manifest['parts'].items()):
            if len(ref['period']) == 7 and ref['period'][:4] < self.year:
                groups.setdefault((ref['source'], ref['period'][:4]), []).append((identity, ref))
        for (source, year), refs in groups.items():
            objects, rows, revisions = {}, [], {}
            for identity, ref in refs:
                part = self.part(source, ref['period'])
                for code, encoded in part['objects'].items():
                    meta = self.manifest['objects'][source + ':' + code]
                    objects[code] = meta
                    body = decode(encoded)
                    rows += [{'code': code, 'date': date, 'values': {k: values[i] for k, values in body['columns'].items()}} for i, date in enumerate(body['dates'])]
                    revisions.setdefault(code, []).extend(body.get('revisions', []))
                    meta['bounds'].pop(ref['period'], None)
            self.upsert(source, objects, rows)
            annual = self.part(source, year)
            for code, changes in revisions.items():
                body = decode(annual['objects'][code])
                body['revisions'] = list({digest(r): r for r in body.get('revisions', []) + changes}.values())
                annual['objects'][code] = encode(body)
            for identity, ref in refs:
                self.manifest['parts'].pop(identity)
                self.parts.pop(identity, None)
                self.manifest['retired'].append({'key': ref['key'], 'retiredAt': self.now})

    def publish(self, write_budget=100, daily_write_budget=150):
        if not 1 <= write_budget <= 1000 or not 1 <= daily_write_budget <= 1000:
            raise ValueError('Valuation write budgets must be between 1 and 1000')
        operation_count = len(self.operations)
        try:
            self.compact_closed_years()
        finally:
            # Compaction is maintenance, not an independently observed fact.
            del self.operations[operation_count:]
        pending = {}
        for identity, part in self.parts.items():
            checksum = digest(part)
            old = self.manifest['parts'].get(identity)
            if old and old['hash'] == checksum:
                continue
            key = PREFIX + identity + ':' + checksum
            serialized = packed(part)
            if len(serialized.encode()) > 8 * 1024 * 1024:
                raise ValueError('Source/period requires explicit subdivision')
            pending[key] = serialized
            self.manifest['parts'][identity] = {'key': key, 'hash': checksum, 'source': part['source'], 'period': part['period'], 'bytes': len(serialized.encode())}
            if old:
                self.manifest['retired'].append({'key': old['key'], 'retiredAt': self.now})
        current = self.read(KEY)
        if (current or {}).get('revision') != self.original.get('revision'):
            raise RuntimeError('Concurrent valuation writer; previous manifest retained')
        reused, missing = 0, {}
        for key, value in pending.items():
            # A prior quota/network interruption can leave an immutable part
            # staged without publishing the manifest. Reuse that exact hash.
            existing = self.read(key)
            if existing is not None:
                if digest(existing) != key.rsplit(':', 1)[-1]:
                    raise ValueError('Existing immutable valuation part is corrupt')
                reused += 1
                continue
            missing[key] = value
        live = {v['key'] for v in self.manifest['parts'].values()}
        cutoff = (dt.datetime.fromisoformat(self.now) - dt.timedelta(days=7)).isoformat(timespec='seconds')
        has_garbage = any(r['retiredAt'] < cutoff and r['key'] not in live for r in self.manifest['retired'])
        # Includes this reservation key and the final manifest; reserve a second
        # manifest update only if eligible cleanup exists. One serialized writer
        # owns this small UTC-day ledger. This is NOT the account's global quota.
        planned_writes = len(missing) + 2 + int(has_garbage)
        day = dt.datetime.fromisoformat(self.now).astimezone(dt.timezone.utc).date().isoformat()
        ledger = self.read(BUDGET_KEY) or {}
        used = ledger.get('reservedWrites', 0) if ledger.get('date') == day else 0
        if isinstance(used, bool) or not isinstance(used, int) or used < 0:
            raise ValueError('Invalid valuation write-budget ledger')
        if planned_writes > write_budget or used + planned_writes > daily_write_budget:
            raise RuntimeError(f'Valuation write budget deferred: need {planned_writes}, run limit {write_budget}, daily remaining {max(0, daily_write_budget - used)}; previous archive retained')
        result = self.kv.put(BUDGET_KEY, packed({'version': 1, 'date': day, 'reservedWrites': used + planned_writes, 'updatedAt': self.now}))
        if not result.get('success'):
            raise RuntimeError('Valuation write-budget reservation failed: ' + str(result.get('error', 'unknown')))
        for key, value in missing.items():
            result = self.kv.put(key, value)
            if not result.get('success'):
                raise RuntimeError('Valuation part staging failed; manifest not replaced: ' + str(result.get('error', 'unknown')))
        self.manifest['generatedAt'] = self.now
        self.manifest['retired'] = list({r['key']: r for r in self.manifest['retired'] if r['key'] not in live}.values())
        self.manifest['revision'] = digest({k: v for k, v in self.manifest.items() if k not in ('revision', 'generatedAt')})
        result = self.kv.put(KEY, packed(self.manifest))
        if not result.get('success'):
            raise RuntimeError('Valuation manifest publication failed')
        # Only this archive's superseded parts are eligible; never enumerate or
        # delete legacy macro keys. Daily writes leave ample reader grace time.
        garbage = [r for r in self.manifest['retired'] if r['retiredAt'] < (dt.datetime.fromisoformat(self.now) - dt.timedelta(days=7)).isoformat(timespec='seconds')]
        removed = []
        for row in garbage:
            if row['key'].startswith(PREFIX) and row['key'] not in live and callable(getattr(self.kv, 'delete', None)):
                if self.kv.delete(row['key']).get('success'):
                    removed.append(row['key'])
        if removed:
            self.manifest['retired'] = [r for r in self.manifest['retired'] if r['key'] not in removed]
            self.manifest['revision'] = digest({k: v for k, v in self.manifest.items() if k not in ('revision', 'generatedAt')})
            self.kv.put(KEY, packed(self.manifest))
        return {'storage': 'kv', 'changedRows': self.changed, 'partWrites': len(pending) - reused, 'reusedParts': reused,
            'objects': len(self.manifest['objects']), 'activeBytes': sum(v['bytes'] for v in self.manifest['parts'].values()) + len(packed(self.manifest).encode()),
            'retiredParts': len(self.manifest['retired']), 'deletedParts': len(removed),
            'writeBudget': {'runLimit': write_budget, 'dailyLimit': daily_write_budget, 'reservedThisRun': planned_writes, 'reservedToday': used + planned_writes}}

"""Single-owner finance KV store. Stable cold pages, one atomic open-month head.

Only a new month seals the previous delta. The two newest dates of each
series stay in the head (not duplicated in the sealed pages). Corrections
to cold dates are actual events, never a second copy of the full dataset.
"""
import base64
import copy
import datetime as dt
import gzip
import hashlib
import json
import time
from collections import defaultdict

from core.macro_core_kv import packed, digest, utc_now

PREFIX = 'finance:single:v2:'
SWITCH = PREFIX + 'enabled'
DOMAINS = ('market', 'estate')
FORMAT = 'finance-single-v2'
MAX_PAGE = 4_000_000
MAX_HEAD = 6_000_000


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def encode(obj):
    raw = packed(obj).encode()
    if len(raw) > 32_000_000:
        raise ValueError('Finance object requires subdivision')
    return base64.b64encode(gzip.compress(raw, compresslevel=5, mtime=0)).decode()


def decode(text):
    import zlib
    stream = zlib.decompressobj(31)
    raw = stream.decompress(base64.b64decode(text, validate=True), 32_000_001)
    if not stream.eof or stream.unused_data or len(raw) > 32_000_000:
        raise ValueError('Corrupt or oversized financial data')
    return json.loads(raw)


def columns(points):
    dates = sorted(points)
    keys = sorted({k for p in points.values() for k in p})
    # Sparse columns distinguish an absent attribute from an explicit null.
    result = {}
    for key in keys:
        present = [i for i, d in enumerate(dates) if key in points[d]]
        values = [points[dates[i]][key] for i in present]
        result[key] = [None if len(present) == len(dates) else present, values]
    return encode([dates, result])


def expand(text):
    dates, fields = decode(text)
    if dates != sorted(set(dates)):
        raise ValueError('Duplicate or unordered dates')
    rows = [{} for _ in dates]
    for key, (indexes, values) in fields.items():
        for i, value in zip(range(len(rows)) if indexes is None else indexes, values, strict=True):
            rows[i][key] = value
    return dict(zip(dates, rows))


def read(kv, key):
    r = kv.get(key)
    if r.get('success'):
        return r['value']
    if r.get('error') == 'not found':
        return None
    raise RuntimeError('KV read failed; no change published')


def batches(kv, keys, size=10):
    keys = sorted(set(keys))
    for i in range(0, len(keys), size):
        batch = keys[i:i + size]
        if not hasattr(kv, 'get_many'):
            yield from ((k, read(kv, k)) for k in batch)
            continue
        for attempt in range(3):
            result = kv.get_many(batch)
            values = result.get('values', {})
            if result.get('success') and all(k in values for k in batch):
                break
            if attempt == 2:
                raise RuntimeError('Unreadable KV batch; no change published')
            time.sleep(2 ** attempt)
        yield from ((k, values[k]) for k in batch)


def require_enabled(kv):
    if json.loads(read(kv, SWITCH) or 'null') != {'format': FORMAT}:
        raise RuntimeError('Single-copy archive not activated; legacy writes forbidden')


def page_key(domain, period, group):
    return PREFIX + domain + ':' + period + ':' + group


def put_checked(kv, key, raw):
    if not key.startswith(PREFIX):
        raise ValueError('Legacy KV is read-only')
    if not kv.put(key, raw).get('success'):
        raise RuntimeError('Finance KV publication refused')
    for pause in (0, 2, 5, 12, 25, 35):
        if pause:
            time.sleep(pause)
        if read(kv, key) == raw:
            return
    raise RuntimeError('KV confirmation pending; do not replay old head')


def make_pages(domain, period, streams):
    groups = defaultdict(dict)
    for sid, points in sorted(streams.items()):
        if points:
            groups[sid.split('.')[2]][sid] = columns(points)
    for group, items in sorted(groups.items()):
        page, size, index = {}, 0, 0
        for sid, value in sorted(items.items()):
            if len(value) > MAX_PAGE:
                raise ValueError('Oversized single series')
            if page and size + len(value) > MAX_PAGE:
                yield page_key(domain, period, group + str(index)), page
                page, size, index = {}, 0, index + 1
            page[sid] = value
            size += len(value)
        if page:
            yield page_key(domain, period, group + str(index)), page


def difference(old, new):
    """Diff against the sealed point. A real A→B→A event must remain visible."""
    delta = {k:v for k,v in new.items() if k not in old or old[k]!=v}
    removed = sorted(set(old)-set(new))
    chain = old.get('revisions',[])
    if 'revisions' in delta and delta['revisions'][:len(chain)] == chain:
        added = delta.pop('revisions')[len(chain):]
        prior = {k:v for k,v in old.items() if k!='revisions'}
        if added and added[0]==prior:
            added = [None]+added[1:]
        delta['_append']=added
    return {'_amend':[removed,delta]}


def amend(prior, change):
    if '_amend' not in change:
        return change
    removed, delta = change['_amend']
    result = {**{k:v for k,v in prior.items() if k not in removed}, **delta}
    if '_append' in result:
        result['revisions']=prior.get('revisions',[])+[
            {k:v for k,v in prior.items() if k!='revisions'} if r is None else r
            for r in result.pop('_append')]
    return result


def merge(rows, changes):
    for sid, points in changes.items():
        for date, point in points.items():
            if point.get('_withdrawn'):
                rows[sid].pop(date, None)
            else:
                rows[sid][date] = amend(rows[sid].get(date),point)


class Book:
    def __init__(self, domain):
        if domain not in DOMAINS:
            raise ValueError('Unknown finance domain')
        self.domain = domain
        self.key = PREFIX + domain
        self.rows = defaultdict(dict)
        self.meta = {}
        self.index = {}
        self.pages = {}
        self.hot = defaultdict(dict)
        self.month = ''
        self.raw = None
        self.before = {}
        self.cold = {}

    @classmethod
    def load(cls, kv, domain, *, enabled=True):
        if enabled:
            require_enabled(kv)
        book = cls(domain)
        book.raw = read(kv, book.key)
        envelope = json.loads(book.raw or '{}')
        if envelope.get('format') != FORMAT or sha(envelope['body']) != envelope['hash']:
            raise ValueError('Invalid finance head')
        h = decode(envelope['body'])
        if h['domain'] != domain:
            raise ValueError('Invalid finance owner')
        book.month, book.pages, book.meta = h['month'], h['pages'], h['meta']
        book.index = h['index']
        for key in book.pages:
            if not key.startswith(book.key + ':'):
                raise ValueError('Invalid finance page reference')
        # Page chronology is stored explicitly: never sort base after patches.
        for key, raw in batches(kv, book.pages, 4):
            if not raw or sha(raw) != book.pages[key]:
                raise ValueError('Missing or corrupt financial page')
            merge(book.rows, {s: expand(v) for s, v in json.loads(raw).items()})
        book.cold = {s:dict(r) for s,r in book.rows.items()}
        book.hot.update(h['hot'])
        merge(book.rows, book.hot)
        for sid, row in book.index.items():
            if len(book.rows[sid]) != row['count'] or digest(book.rows[sid]) != row['hash']:
                raise ValueError('Financial observations changed: ' + sid)
        if book.rows.keys() != book.index.keys():
            raise ValueError('Unexpected financial stream')
        book.before = {s: dict(r) for s, r in book.rows.items()}
        return book

    def plan(self, month=None):
        month = month or dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime('%Y-%m')
        if self.month > month:
            raise ValueError('Clock precedes existing head')
        if self.before.keys() - self.rows.keys():
            raise ValueError('Missing financial stream')
        pages = {}
        seal = defaultdict(dict)
        if not self.raw:
            for sid, rows in self.rows.items():
                dates = sorted(rows)
                seal[sid] = {d: rows[d] for d in dates[:-2]}
                self.hot[sid] = {d: rows[d] for d in dates[-2:]}
        elif self.month != month:
            for sid, changes in self.hot.items():
                recent = set(sorted(self.before.get(sid, {}))[-2:])
                for d in list(changes):
                    if d not in recent:
                        seal[sid][d] = changes.pop(d)
        if self.raw:
            for sid in seal:
                self.cold.setdefault(sid,{})
            merge(self.cold,seal)
        for key, page in make_pages(self.domain, self.month or '0000-00', seal):
            pages[key] = packed(page)
            if key in self.pages:
                raise ValueError('Month already sealed')
            self.pages[key] = sha(pages[key])
            for sid in page:
                self.index.setdefault(sid, {}).setdefault('pages', []).append(key)
        changed = 0
        for sid, rows in self.rows.items():
            previous = self.before.get(sid, {})
            if self.raw:
                for d in previous.keys() - rows.keys():
                    if not sid.startswith('estate.kvcore.estate_chengdu_land.'):
                        raise ValueError('Refusing loss of history: ' + sid)
                    self.hot[sid][d] = {'_withdrawn': True}
                    if d not in self.cold.get(sid,{}):
                        self.hot[sid][d]['prior'] = previous[d]
                    changed += 1
                for d, point in rows.items():
                    if point != previous.get(d):
                        base = self.cold.get(sid,{}).get(d)
                        self.hot[sid][d] = difference(base,point) if base is not None else point
                        changed += 1
            dates = sorted(rows)
            item = self.index.setdefault(sid, {})
            item.update(count=len(rows), hash=digest(rows), tail=dates[-2:], first=dates[0] if dates else None)
        self.month = month
        body = encode(dict(domain=self.domain, month=month, pages=self.pages, meta=self.meta,
                           index=self.index, hot=self.hot))
        head = packed(dict(format=FORMAT, hash=sha(body), body=body))
        if len(head) > MAX_HEAD:
            raise ValueError('Finance delta exceeds atomic head limit')
        return pages, head, changed

    def publish(self, kv, *, bootstrap=False, month=None, guard=None):
        pages, head, changes = self.plan(month)
        if len(pages)>90 or sum(map(len,pages.values()))+len(head)>55_000_000:
            raise ValueError('Exceeds per-domain write budget')
        if bootstrap != (self.raw is None):
            raise ValueError('Bootstrap mode mismatch')
        expected = self.raw
        if read(kv, self.key) != expected:
            raise RuntimeError('Concurrent finance writer; reload before retry')
        if not bootstrap:
            require_enabled(kv)
        staged = 0
        for key, old in batches(kv, pages, 4):
            raw = pages[key]
            if old == raw:
                continue
            if old is not None:
                raise RuntimeError('Sealed page collision')
            put_checked(kv, key, raw)
            staged += len(raw)
        if guard:
            guard()
        if read(kv, self.key) != expected:
            raise RuntimeError('Concurrent finance publication')
        if head != expected:
            put_checked(kv, self.key, head)
            staged += len(head)
        return dict(changes=changes, pages=len(pages), headBytes=len(head), writtenBytes=staged)

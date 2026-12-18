"""Historical provenance, not another query database.

Only use immutable bootstrap pages as a dictionary. A moving head is NEVER
used to decode an older document. Gzip transport in valuation/land is
normalized before comparison; all decoded fields and their order survive.
"""
import base64
import hashlib
import json
import lzma
import re

from core.finance_book import PREFIX, expand, sha
from core.finance_codec import F, VAL, resolve
from core.macro_core_kv import packed, digest
from core.valuation_kv import decode as valuation_decode
from core.chengdu_land import decode_ledger
from core.finance_evidence import require

VAL_PREFIX = 'valuation:history:v1:'
LAND_PREFIX = 'estate:chengdu-land:v1:'
KEY = PREFIX + 'provenance:20261213'
MAGIC = 'p1:'
MAX_PACK = 20_000_000
MAX_LINE = 64 * 1024 * 1024


def ordered(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False)


def canonical(key, raw):
    """Remove only the gzip envelope. Never round, fill, or reorder observations."""
    if key.startswith(LAND_PREFIX):
        body = decode_ledger(raw)
        require(key == LAND_PREFIX + str(body['year']) + ':' + digest(body), 'Wrong land identity')
        return body
    obj = json.loads(raw)
    if key.startswith(VAL_PREFIX):
        require(key == VAL_PREFIX + obj['source'] + ':' + obj['period'] + ':' + sha(raw),
                'Wrong valuation identity')
        obj['objects'] = {code: valuation_decode(data) for code, data in obj['objects'].items()}
    else:
        require((ordered(obj) if key==F else packed(obj)) == raw, 'Noncanonical input: '+key)
    return obj


class Basis:
    """A fixed set of checked, sealed V2 pages, independent of later patches."""
    def __init__(self, pages, read):
        self.rows = {}
        self.pages = pages
        for key, expected in pages.items():
            require(any(key.startswith(PREFIX + d + ':0000-00:') for d in ('market','estate')),
                    'Reference to mutable page')
            raw = read(key)
            require(raw and sha(raw) == expected, 'Unverified sealed dictionary')
            for sid, stream in json.loads(raw).items():
                require(sid not in self.rows, 'Repeated sealed stream')
                self.rows[sid] = expand(stream)

    def lookup(self, sid, day):
        p = self.rows.get(sid, {}).get(day)
        if not p:
            return {}
        if 'ref' in p and day not in self.rows.get(p['ref'][0], {}):
            return {}
        return resolve(self, day, p)


def delta(old, value):
    # A missing field, an explicit null, an integer and a float are distinct.
    if not old:
        return value
    removed = sorted(old.keys() - value.keys())
    updates = {k: v for k,v in value.items() if k not in old or old[k] != v
               or type(old[k]) is not type(v) or isinstance(v, (list,dict,float)) and packed(old[k]) != packed(v)}
    return [removed, updates] if removed or updates else None


def apply_delta(old, diff):
    if isinstance(diff,dict):
        return diff
    if diff is None:
        return old
    removed, updates = diff
    return {**{k:v for k,v in old.items() if k not in removed}, **updates}


# Boundary selection resets at each record; appending to a time series does not
# shift every chunk. Dedup across publishers is byte-only, never a series alias.
BOUNDARY = re.compile(r'\},\{|\],\[|\n|0,|,"date":')


def split_text(text):
    start = 0
    while start < len(text):
        end = BOUNDARY.search(text, start + 256, start + 2048)
        stop = end.end() if end else min(len(text), start + 2048)
        yield text[start:stop]
        start = stop


class Pieces:
    def __init__(self):
        self.ids = {}
        self.literals = []

    def encode(self, text):
        refs = []
        for chunk in split_text(text):
            h = hashlib.sha256(chunk.encode()).digest()
            if h in self.ids:
                refs.append(self.ids[h])
            else:
                self.ids[h] = len(self.ids)
                refs.append(chunk)
        return refs

    def decode(self, refs):
        chunks = []
        for item in refs:
            if isinstance(item,str):
                self.literals.append(item)
                chunks.append(item)
            else:
                require(0 <= item < len(self.literals), 'Invalid evidence reference')
                chunks.append(self.literals[item])
        return ''.join(chunks)


def transform(key, obj, base, pieces, *, restore=False):
    """Bidirectional, schema-specific projection. Copy on write, never edit V2."""
    def patch(old, data):
        return apply_delta(old, data) if restore else delta(old, data)

    def value(sid, day, data):
        row = base.lookup(sid, day)
        return patch({'value':row['value']} if 'value' in row else {}, data)

    if key.startswith(VAL_PREFIX):
        def columns(code, data):
            sid = VAL + obj['source'] + '.' + code
            dates = data['dates']
            if restore:
                fields, patches = data['columns']
                result = {k:[] for k in fields}
                for day, p in zip(dates, patches, strict=True):
                    row = value(sid, day, p)['value']
                    for k in fields:
                        result[k].append(row[k])
            else:
                fields = sorted(data['columns'])
                require(all(len(col)==len(dates) for col in data['columns'].values()), 'Ragged valuation')
                result = [fields, [value(sid, day, {'value':{k:data['columns'][k][i] for k in fields}})
                                   for i,day in enumerate(dates)]]
            return dict(data,columns=result)
        return dict(obj,objects={c:columns(c,data) for c,data in obj['objects'].items()})
    if key.startswith(LAND_PREFIX):
        sid = 'estate.ledger.land.' + str(obj['year'])
        def notice(uid, body):
            result = value(sid,uid,body if restore else {'value':body})
            return result['value'] if restore else result
        return dict(obj,notices={uid:notice(uid,n) for uid,n in obj['notices'].items()})
    if key == F:
        def funding(s):
            def point(day, v):
                p = value(s['id'],day,v if restore else {'value':v})
                return [day,p['value'] if restore else p]
            return dict(s,points=[point(*p) for p in s['points']])
        return dict(obj,payload=dict(obj['payload'],series=[funding(s) for s in obj['payload']['series']]))
    if ':year:' in key:
        def point(sid, day, data):
            old = base.lookup(sid,day)
            return patch(dict(old,date=day) if old else {},data)
        return dict(obj,series={sid:dict(s,points={d:point(sid,d,v) for d,v in s['points'].items()})
                                for sid,s in obj['series'].items()})
    if ':release:' in key:
        domain = 'estate' if key.startswith('estate:') else 'finance'
        result = dict(obj)
        if 'text' in obj and obj['text'] is not None:
            result['text'] = pieces.decode(obj['text']) if restore else pieces.encode(obj['text'])
        def record(row):
            sid = domain + '.kvcore.' + obj['group'] + '.' + row['metric']
            prior = base.lookup(sid,row['date'])
            if restore:
                return row if 'value' in row else dict(row,value=prior['value'])
            require('value' in row, 'Missing published value')
            if 'value' in prior and packed(prior['value']) == packed(row['value']):
                return {k:v for k,v in row.items() if k!='value'}
            return row
        result['records'] = [record(r) for r in obj['records']]
        return result
    return obj


def pack_stream(base, documents):
    """Single bounded provenance stream. No file or KV staging snapshots."""
    stream = lzma.LZMACompressor(filters=[
        {'id':lzma.FILTER_LZMA2, 'preset':2, 'dict_size':64 * 1024 * 1024}])
    out = bytearray()
    pieces = Pieces()
    facts = []

    def emit(record):
        line = ordered(record).encode() + b'\n'
        require(len(line) < MAX_LINE, 'Provenance entry too large')
        out.extend(stream.compress(line))

    emit(base.pages)
    for key,raw in documents:
        obj = canonical(key, raw)
        row = [key, sha(raw), len(raw.encode()), digest(obj)]
        facts.append(row)
        emit([row, transform(key,obj,base,pieces)])
    out.extend(stream.flush())
    value = MAGIC + base64.b64encode(out).decode('ascii')
    require(len(value) <= MAX_PACK, 'Unexpected provenance size')
    return value, sorted(facts)


def lines(value):
    require(value.startswith(MAGIC) and len(value)<=MAX_PACK, 'Invalid provenance envelope')
    stream = lzma.LZMADecompressor(format=lzma.FORMAT_XZ,memlimit=96*1024*1024)
    block = base64.b64decode(value[len(MAGIC):],validate=True)
    carry = b''
    total = 0
    while not stream.eof:
        require(block or not stream.needs_input, 'Truncated provenance stream')
        data = stream.decompress(block, max_length=4*1024*1024)
        block = b''
        total += len(data)
        require(total < 1200*1024*1024, 'Provenance overrun')
        records = (carry + data).split(b'\n')
        carry = records.pop()
        require(len(carry)<MAX_LINE, 'Oversized provenance line')
        for record in records:
            yield json.loads(record)
    require(not carry and not stream.unused_data, 'Trailing provenance bytes')


def unpack_stream(value, base):
    items = lines(value)
    require(next(items) == base.pages, 'Different sealed pages')
    pieces = Pieces()
    for row, obj in items:
        key, fingerprint, size, normalized = row
        restored = transform(key,obj,base,pieces,restore=True)
        require(digest(restored)==normalized, 'Historical record changed: '+key)
        if not key.startswith((VAL_PREFIX,LAND_PREFIX)):
            body = ordered(restored) if key==F else packed(restored)
            require(sha(body)==fingerprint and len(body.encode())==size, 'Original byte drift: '+key)
        yield row, restored

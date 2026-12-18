"""One-time V2 cold evidence: reversible blocks, never a second live series."""
import base64
import datetime as dt
import json
import lzma
import time

import requests

from core.finance_book import Book, PREFIX, SWITCH, FORMAT, sha
from core.finance_codec import M, E, V, F
from core.macro_core_kv import digest, packed

# Independent preflight commitments for this frozen inventory only.
NAMESPACE_HASH = '727471db395333affbdf77745e21121ce70cffd964864e0c18b5312938652283'
MANIFEST_HASH = 'ec964852351cf3bd2cadfc0622376d28e51f3cadbee864edcf1dc57fa6f54942'
NAME_HASH = '4f6f862bd2e3720db2e22a9c9795f1a6111793fb2eed01e878e53b1c54435d3c'
ROW_HASH = '8431ece2638aaafaf84d232bd364f33ba186fb5937e4a71878d168b265295cdf'
COUNT = 3568
TOTAL = 716656232
TARGETS = ('macro:core:v1:release:', 'macro:core:v1:year:',
           'estate:core:v1:release:', 'estate:core:v1:year:')
ROOT = PREFIX + 'evidence:20261213:'
INDEX = ROOT + 'index'
PROGRESS = ROOT + 'permit'
WAVE = 900
MAX_RAW = 14 * 1024 * 1024
MAX_ITEMS = 75
START = dt.date(2026, 12, 15)
END = dt.date(2026, 12, 21)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def utcday():
    return dt.datetime.now(dt.timezone.utc).date()


def check_window(day):
    require(START <= day <= END and day == utcday(), 'Outside authorized UTC day')


def validate_index(rows):
    require(len(rows) == COUNT and digest(rows) == ROW_HASH, 'Evidence index commitment mismatch')
    names = [k for k, _, _ in rows]
    require(names == sorted(set(names)) and digest(names) == NAME_HASH, 'Unexpected key set')
    require(all(k.startswith(TARGETS) and 0 < n <= MAX_RAW for k, _, n in rows)
            and sum(n for _, _, n in rows) == TOTAL, 'Invalid evidence scope or size')
    return rows


def partitions(rows):
    """Stable layout v1. Keep independent of how many keys have already retired."""
    ordered = sorted(rows, key=lambda r: (-r[2], r[0]))
    for offset in range(0, len(rows), WAVE):
        batch, used, number = [], 0, 0
        wave = offset // WAVE
        for row in sorted(ordered[offset:offset + WAVE]):
            if batch and (used + row[2] > MAX_RAW or len(batch) >= MAX_ITEMS):
                yield wave, ROOT + f'{wave}:{number:03d}', batch
                batch, used, number = [], 0, number + 1
            batch.append(row)
            used += row[2]
        if batch:
            yield wave, ROOT + f'{wave}:{number:03d}', batch


def encode(data):
    require(0 < len(data) <= MAX_RAW, 'Invalid source byte count')
    filters = [{'id': lzma.FILTER_LZMA2, 'preset': 2, 'dict_size': 16 * 1024 * 1024}]
    return 'xz1:' + base64.b64encode(lzma.compress(data, filters=filters)).decode('ascii')


def unpack(value, limit):
    require(isinstance(value, str) and value.startswith('xz1:'), 'Missing or unknown evidence block')
    reader = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=48 * 1024 * 1024)
    data = reader.decompress(base64.b64decode(value[4:], validate=True), max_length=limit+1)
    require(reader.eof and not reader.unused_data and len(data) <= limit, 'Invalid evidence block')
    return data


def decode_index(value):
    return validate_index(json.loads(unpack(value, 2 * 1024 * 1024)))


def verify_block(batch, raw):
    expected = sum(row[2] for row in batch)
    data = unpack(raw, expected)
    require(len(data) == expected, 'Wrong decoded length')
    offset = 0
    values = {}
    for key, expected_hash, n in batch:
        value = data[offset:offset+n].decode('utf8')
        require(sha(value) == expected_hash, 'Restored evidence differs from original')
        values[key] = value
        offset += n
    return values


def read_many(kv, keys, *, nullable=False):
    if not keys:
        return {}
    for delay in (0, 2, 5):
        if delay:
            time.sleep(delay)
        response = kv.get_many(keys)
        values = response.get('values', {})
        if response.get('success') and set(values) == set(keys) and all(
                isinstance(v, str) or (nullable and v is None) for v in values.values()):
            return values
    if len(keys) == 1:
        raise RuntimeError('KV could not confirm an exact read')
    mid = len(keys)//2
    return {**read_many(kv, keys[:mid], nullable=nullable),
            **read_many(kv, keys[mid:], nullable=nullable)}


def get(kv, key):
    for delay in (0, 2, 5):
        if delay:
            time.sleep(delay)
        response = kv.get(key)
        if response.get('success') and isinstance(response.get('value'), str):
            return response['value']
        if not response.get('success') and response.get('error') == 'not found':
            return None
    raise RuntimeError('KV read failed')


def verified_write(kv, key, value):
    require(key.startswith(ROOT), 'Not evidence storage')
    if key != PROGRESS:
        require(get(kv, key) is None, 'Refusing to overwrite an existing block')
    require(kv.put(key, value).get('success'), 'KV upload not confirmed; stop')
    for delay in (0, 2, 5, 10, 20, 35):
        if delay:
            time.sleep(delay)
        raw = get(kv, key)
        if raw == value:
            return raw
    raise RuntimeError('KV readback differs; no removal allowed')


def restore(kv, key):
    """Resolve a legacy pointer from V2 in memory without recreating a V1 key."""
    require(key.startswith(TARGETS), 'Outside evidence scope')
    from core.finance_provenance import KEY as provenance_key
    if get(kv,provenance_key) is not None:
        from core.finance_cutover import recover
        return packed(recover(kv,key))
    index = get(kv, INDEX)
    if index is not None:
        for _, name, batch in partitions(decode_index(index)):
            if any(k == key for k, _, _ in batch):
                raw = get(kv, name)
                if raw is not None:
                    return verify_block(batch, raw)[key]
                old = get(kv, key)
                require(old is not None and any(k == key and sha(old) == h for k, h, _ in batch),
                        'Incomplete evidence')
                return old
        raise KeyError(key)
    return get(kv, key)


def endpoint(kv):
    require(sha('phase1:' + kv.namespace_id) == NAMESPACE_HASH, 'Wrong migration namespace')
    return f'{kv.API_BASE}/accounts/{kv.account_id}/storage/kv/namespaces/{kv.namespace_id}'


def list_prefix(kv, prefix):
    cursor, seen = '', set()
    for _ in range(8):
        params = {'prefix': prefix, 'limit': 1000}
        if cursor:
            params['cursor'] = cursor
        for delay in (0, 3, 10):
            if delay:
                time.sleep(delay)
            try:
                response = kv.transport.get(endpoint(kv)+'/keys', params=params, timeout=45,
                    headers={'Authorization':'Bearer '+kv.api_token}, allow_redirects=False)
                if response.status_code == 200 and response.json().get('success'):
                    break
            except (requests.RequestException, ValueError):
                pass
        else:
            raise RuntimeError('Cannot enumerate frozen scope')
        page = response.json()
        for item in page['result']:
            key = item['name']
            require(key.startswith(prefix) and key not in seen and not item.get('expiration')
                    and not item.get('metadata'), 'Unexpected, duplicate, annotated or expiring key')
            seen.add(key)
        cursor = page['result_info'].get('cursor')
        if not cursor:
            return seen
    raise RuntimeError('Unbounded inventory')


def inventory(kv):
    return set().union(*(list_prefix(kv, p) for p in TARGETS))


def check_live(kv):
    heads = read_many(kv, [M, E, V, F])
    require(digest({k:sha(raw) for k,raw in heads.items()}) == MANIFEST_HASH,
            'Frozen manifests changed')
    for domain,names in [('market',(M,V,F)), ('estate',(E,))]:
        book = Book.load(kv, domain)
        expected = digest({k:json.loads(heads[k]) for k in names})
        require(book.meta.get('legacyDigest') == expected, 'Wrong V2 ancestry')
        print(f'Validated {domain}: {len(book.index)} streams, {len(book.pages)} sealed pages',flush=True)
        del book


def build_index(kv, names):
    require(len(names) == COUNT and digest(sorted(names)) == NAME_HASH, 'Unexpected initial inventory')
    # Bound memory, never store an uncompressed copy outside this runner.
    ordered = sorted(names, key=sha)
    rows = []
    for start in range(0,len(ordered),12):
        values = read_many(kv,ordered[start:start+12])
        rows.extend([k,sha(raw),len(raw.encode())] for k,raw in values.items())
        if len(rows)%600 == 0:
            print('Verified source fingerprints:',len(rows),flush=True)
    return validate_index(sorted(rows))


def read_source(kv, batch):
    data = {}
    for start in range(0,len(batch),25):
        data.update(read_many(kv, [k for k,_,_ in batch[start:start+25]]))
    for key,h,n in batch:
        require(sha(data[key]) == h and len(data[key].encode()) == n, 'Source changed since audit')
    return data


def stage_block(kv, name, batch, listed):
    """Write once, then verify the whole wave after a shared propagation wait."""
    require(name.startswith(ROOT) and name not in (INDEX, PROGRESS), 'Not an evidence block')
    raw = get(kv, name)
    if raw is not None:
        verify_block(batch,raw)
        return None
    require(name not in listed, 'Listed evidence not readable; refuse overwrite')
    original = read_source(kv, batch)
    encoded = encode(b''.join(original[k].encode() for k,_,_ in batch))
    require(verify_block(batch,encoded) == original, 'Compression failed')
    require(get(kv,name) is None, 'Unexpected concurrent block; stop')
    require(kv.put(name,encoded).get('success'), 'KV upload not confirmed; stop')
    return sha(encoded)


def retire(kv, day, wave, rows, name, permit):
    # No arbitrary-key delete API: derive exactly one batch from the pinned inventory.
    validate_index(rows)
    batch = next(b for w,n,b in partitions(rows) if w == wave and n == name)
    require(get(kv,PROGRESS) == permit and permit == packed({'date':day.isoformat(),'wave':wave}),
            'Daily authorization changed')
    require(json.loads(get(kv,SWITCH) or 'null') == {'format':FORMAT}, 'V2 switch changed')
    require(decode_index(get(kv,INDEX)) == rows, 'Index changed before removal')
    present = []
    for i in range(0,len(batch),25):
        group = batch[i:i+25]
        live = read_many(kv,[k for k,_,_ in group],nullable=True)
        for k,h,n in group:
            if live[k] is None:
                require(get(kv,k) is None,'Original still visible, rerun later')
            else:
                require(sha(live[k]) == h and len(live[k].encode()) == n,'Changed original')
                present.append(k)
    restored = verify_block(batch,get(kv,name))
    require(all(k in restored and k.startswith(TARGETS) for k in present), 'Unsafe retirement')
    if not present:
        return 0
    check_window(day)
    # Never retry an ambiguous destructive response. Resume by inspecting actual state.
    response = kv.transport.post(endpoint(kv)+'/bulk/delete',json=present,
        headers={'Authorization':'Bearer '+kv.api_token},allow_redirects=False,timeout=60)
    require(response.status_code == 200,'Cloudflare did not confirm retirement')
    body = response.json()
    result = body.get('result') or {}
    require(body.get('success') and result.get('successful_key_count') == len(present)
            and not result.get('unsuccessful_keys'), 'Partial or ambiguous removal; halt')
    return len(present)


def inspect(kv, rows):
    present = inventory(kv)
    require(present <= {k for k,_,_ in rows},'Unexpected new source keys')
    stored = list_prefix(kv, ROOT)
    expected = {name for _,name,_ in partitions(rows)}
    require(INDEX in stored and stored <= expected | {INDEX,PROGRESS}, 'Unexpected evidence inventory')
    index = get(kv,INDEX)
    require(decode_index(index) == rows,'Remote index verification failed')
    permit = get(kv,PROGRESS)
    require((permit is not None) == (PROGRESS in stored),'Permit not propagated')
    compressed = len(index)+len(permit or '')
    pending = set()
    covered = set()
    for wave,name,batch in partitions(rows):
        originals = {k for k,_,_ in batch}
        if name in stored:
            raw = get(kv,name)
            verify_block(batch,raw)
            compressed += len(raw)
            covered.update(originals)
        else:
            require(originals <= present,'Old key absent without verified evidence')
        if originals & present:
            pending.add(wave)
    removed = sum(n for k,_,n in rows if k not in present)
    summary = dict(remaining=len(present), retired=COUNT-len(present), covered=len(covered),
                   retiredBytes=removed, evidenceBytes=compressed, netBytes=removed-compressed,
                   pending=sorted(pending))
    print('Verified KV inventory:',packed(summary),flush=True)
    return summary


def reserve(kv, day, wave):
    check_window(day)
    prior = get(kv,PROGRESS)
    if prior is not None:
        last = json.loads(prior)
        previous = dt.date.fromisoformat(last['date'])
        require(previous <= day and last['wave'] <= wave <= last['wave']+1,'Invalid migration progress')
        if previous == day:
            return prior if last['wave'] == wave else None
    else:
        require(wave == 0,'Missing previous wave permit')
    return verified_write(kv,PROGRESS,packed({'date':day.isoformat(),'wave':wave}))


def run(kv, mode):
    require(mode in ('audit','start','resume'),'Unknown migration mode')
    if getattr(kv,'finance_remote',False):
        require(mode=='audit','Four production waves are closed; no restart permitted')
    day = utcday()
    if mode != 'audit':
        check_window(day)
    endpoint(kv)
    check_live(kv)
    index = get(kv,INDEX)
    if index is None:
        require(mode == 'start' and not list_prefix(kv,ROOT),'Initialization requires explicit start')
        rows = build_index(kv, inventory(kv))
        check_window(day)
        index = verified_write(kv,INDEX,encode(packed(rows).encode()))
    rows = decode_index(index)
    before = inspect(kv,rows)
    if mode == 'audit' or not before['pending']:
        return before
    wave = before['pending'][0]
    permit = reserve(kv,day,wave)
    if not permit:
        print('UTC allowance already used; no further action today')
        return before
    selected = [(name,batch) for w,name,batch in partitions(rows) if w==wave]
    listed = list_prefix(kv,ROOT)
    created = {}
    for i,(name,batch) in enumerate(selected,1):
        check_window(day)
        fingerprint = stage_block(kv,name,batch,listed)
        if fingerprint is not None:
            created[name] = fingerprint
        if i%8 == 0:
            print('Blocks staged or reused:',i,'of',len(selected),flush=True)
    # No old value is removed until the entire wave has propagated and restored.
    if created:
        for _ in range(3):
            time.sleep(25)
    require({name for name,_ in selected} <= list_prefix(kv,ROOT), 'Incomplete staged wave')
    for name,batch in selected:
        raw = get(kv,name)
        if name in created and (raw is None or sha(raw) != created[name]):
            raise RuntimeError('KV readback differs; no removal allowed')
        verify_block(batch,raw)
    print('First restore passed for wave',wave+1,'new blocks:',len(created),flush=True)
    check_live(kv)
    staged = inspect(kv,rows)
    require(staged['retired'] == before['retired'],'Concurrent removal detected')
    count = 0
    for name,batch in selected:
        count += retire(kv,day,wave,rows,name,permit)
        print('Verified and retired in wave:',count,flush=True)
    check_live(kv)
    for delay in (0,10,25,40):
        if delay:
            time.sleep(delay)
        after = inspect(kv,rows)
        if wave not in after['pending'] and after['retired'] == before['retired']+count:
            print('This run net bytes released:',after['netBytes']-before['netBytes'],flush=True)
            return after
    raise RuntimeError('Retirement not yet visible or count mismatch; audit before resuming')

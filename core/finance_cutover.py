"""Fixed cutover of the frozen 2026-12-13 corpus. All queries are KV-only."""
import datetime as dt
import json
import time
from collections import Counter

from core import finance_evidence as ev
from core import finance_provenance as prov
from core.finance_book import Book, PREFIX, SWITCH, FORMAT, sha, decode
from core.finance_codec import M,E,V,F, resolve
from core.finance_evidence import get, read_many, require, list_prefix
from core.macro_core_kv import digest, packed

HEADS = (M,E,V,F)
EXTRA = {
    prov.VAL_PREFIX: (216,17488372,'94b77ea3b4f1d88b0a404cab329b7e1e0a8057858966c8a303d2927f48f588d2'),
    prov.LAND_PREFIX: (32,986984,'33090690602ee5d21775b0a7d49f9602ade8ede944ee01649449631b35e01fdb'),
}
BLOCK_HASH = 'fc3bd9fc769d2921cd0c6ef476b2d12bb27b07a6a0365d3fbf1567f62336cdd4'
OLD_SIZE = 738802418
STAGE_SIZE = 15496678


def fixed_sources(kv):
    """Check exact 4/4 coverage and four V1 manifests before obtaining any inputs."""
    ev.endpoint(kv)
    require(not ev.inventory(kv), 'Original wave keys still present')
    rows = ev.decode_index(get(kv,ev.INDEX))
    parts = list(ev.partitions(rows))
    permit = get(kv,ev.PROGRESS)
    require(json.loads(permit)['wave']==3 and len(parts)==80, 'Pending evidence waves')
    names = {n for w,n,b in parts}
    require(list_prefix(kv,ev.ROOT)==names|{ev.INDEX,ev.PROGRESS},'Missing or extra blocks')
    heads = read_many(kv,HEADS)
    require(digest({k:sha(v) for k,v in heads.items()})==ev.MANIFEST_HASH, 'Legacy head drift')
    return heads, parts


def assemble(kv, heads, parts):
    extra = {}
    for prefix, (count,size,expected) in EXTRA.items():
        keys = sorted(list_prefix(kv,prefix))
        require(len(keys)==count,'Extra inventory drift')
        for i in range(0,count,10):
            extra.update(read_many(kv,keys[i:i+10]))
        require(digest([[k,sha(extra[k]),len(extra[k].encode())] for k in keys])==expected,
                'Legacy values changed')
    v = json.loads(heads[V])
    active = {r['key'] for r in v['parts'].values()}
    retired = {r['key'] for r in v['retired']}
    require(active|retired == {k for k in extra if k.startswith(prov.VAL_PREFIX)},
            'Unknown valuation parts')
    blocks = {name:get(kv,name) for w,name,b in parts}
    require(digest({k:sha(v) for k,v in blocks.items()})==BLOCK_HASH, 'Block drift')
    return extra, blocks


def sources(heads, parts, extra, blocks):
    yield from sorted(heads.items())
    yield from sorted(extra.items())
    for w,name,batch in parts:
        for key, raw in ev.verify_block(batch,blocks[name]).items():
            if ':release:' in key:
                obj = json.loads(raw)
                fields = ('group','url','publishedAt','publishedDate','records','schema','text')
                require(key.rsplit(':',1)[1]==obj['hash']==digest({f:obj.get(f) for f in fields}),
                        'Release fingerprint mismatch')
            else:
                require(key.endswith(':'+sha(raw)), 'Year fingerprint mismatch')
            yield key, raw


def sealed(kv):
    pages = {}
    for domain in ('market','estate'):
        raw = json.loads(get(kv,PREFIX+domain))
        require(raw['format']==FORMAT and sha(raw['body'])==raw['hash'], 'Invalid current head')
        pages.update({k:h for k,h in decode(raw['body'])['pages'].items()
                      if k.startswith(PREFIX+domain+':0000-00:')})
    require(len(pages)==54, 'Changed dictionary scope')
    return prov.Basis(pages,lambda key:get(kv,key))


PROOF = '9f0d0da4373fee28900ed1177de9830621ec74ec0e6abc0dfedcf1812e5822da'


def prove_rows(values):
    require(len(values)==3820 and sum(r[2] for r in values)==OLD_SIZE,
            'Unexpected object count or total size')
    require(len({r[0] for r in values})==len(values) and digest(sorted(values))==PROOF,
            'Historical proof does not match the independent read')
    ev.validate_index([r[:3] for r in sorted(values) if r[0].startswith(ev.TARGETS)])


def match(book, sid, day, old, counts, active):
    """Classify an old fact independently of exact restoration, never collapse changes."""
    current = book.rows.get(sid,{}).get(day)
    if current is None:
        require(not active, 'Missing live date: '+sid+' '+day)
        counts['onlyInProvenance'] += 1
        return
    now = resolve(book,day,current)
    same = old['value']==now['value']
    prior = now.get('revisions',[])
    if active and old.get('revisions'):
        require(old['revisions']==prior[:len(old['revisions'])] or now.get('inactive'),
                'Original revision prefix missing: '+sid+' '+day)
        counts['originalRevisions'] += len(old['revisions'])
    if same:
        counts['equalValue'] += 1
        if old.get('sourceUrl') and old['sourceUrl'] != now.get('sourceUrl'):
            counts['distinctSource'] += 1
    elif any(old['value']==r.get('before',r.get('value',r)) for r in prior):
        counts['earlierRevision'] += 1
    else:
        require(not active,'Unexplained active value change: '+sid+' '+day)
        counts['distinctVintage'] += 1
        if day=='2026-12-07':
            counts['dec07:'+sid] += 1


def audit_history(raw,base,books):
    heads, required, pointers, rows = {}, set(), set(), []
    current, retired = Counter(), Counter()
    for row,obj in prov.unpack_stream(raw,base):
        rows.append(row)
        key = row[0]
        if key in HEADS:
            heads[key]=obj
            required.update(v['key'] for v in obj.get('parts',{}).values())
            required.update(v['key'] for v in obj.get('landLedgers',{}).values())
            required.update(v['key'] for v in obj.get('documents',{}).values())
            if key==F:
                require(digest(obj['payload'])==obj['revision'],'Funding fingerprint')
                for series in obj['payload']['series']:
                    for day,value in series['points']:
                        match(books['market'],series['id'],day,{'value':value},current,True)
            continue
        active = key in required
        counts = current if active else retired
        if key.startswith(prov.VAL_PREFIX):
            for code,data in obj['objects'].items():
                sid = prov.VAL + obj['source'] + '.' + code
                for i,day in enumerate(data['dates']):
                    point = {'value':{m:c[i] for m,c in data['columns'].items()}}
                    match(books['market'],sid,day,point,counts,active)
                for rev in data['revisions']:
                    if active:
                        p = books['market'].rows[sid].get(rev['date'],{})
                        revisions = p.get('revisions',[])
                        withdrawn = books['market'].meta.get('withdrawnVal',{}).get(
                            obj['source']+':'+code+':'+obj['period'],{}).get(rev['date'],[])
                        require(rev in revisions or rev in withdrawn, 'Missing valuation revision')
                    counts['valuationRevisions'] += 1
        elif key.startswith(prov.LAND_PREFIX):
            for uid,notice in obj['notices'].items():
                match(books['estate'],'estate.ledger.land.'+str(obj['year']),uid,
                      {'value':notice},counts,active)
        elif ':year:' in key:
            book = books['estate' if key.startswith('estate:') else 'market']
            for sid,meta in obj['series'].items():
                if active:
                    live = book.meta['core']['series'][sid]
                    require(all(meta[k]==live[k] for k in ('frequency','unit')), 'Different unit or frequency')
                for day,point in meta['points'].items():
                    require(day==point['date'], 'Wrong historical date')
                    match(book,sid,day,point,counts,active)
                    pointers.add(point['releaseKey'])
                    pointers.update(r['releaseKey'] for r in point.get('revisions',[]))
        else:
            if obj.get('previousVersion'):
                pointers.add(obj['previousVersion'])
            counts['releaseRecords'] += len(obj['records'])
    prove_rows(rows)
    names = {r[0] for r in rows}
    require(required<=names and pointers<=names, 'Unresolved historical reference')
    for d,keys in [('market',(M,V,F)),('estate',(E,))]:
        require(books[d].meta['legacyDigest']==digest({k:heads[k] for k in keys}),'Drifted ancestry')
    print('Verified original facts:',dict(current),'other versions:',dict(retired),flush=True)
    return sorted(rows)


# A single confirmed provenance key under V2, never one per run. This job
# cannot be used as a general KV delete client. Only one live execution on main.
def live(kv):
    ev.endpoint(kv)
    return {d:Book.load(kv,d) for d in ('market','estate')}


def current_pages(books):
    pages = {}
    for d,book in books.items():
        pages.update({k:h for k,h in book.pages.items() if k.startswith(PREFIX+d+':0000-00:')})
    require(len(pages)==54, 'Wrong bootstrap page count')
    return pages


def frozen_names(kv):
    require(not ev.inventory(kv),'Unexpected newly created V1 evidence')
    return (list_prefix(kv,ev.ROOT) | list_prefix(kv,prov.VAL_PREFIX)
            | list_prefix(kv,prov.LAND_PREFIX) | {k for k in HEADS if get(kv,k) is not None})


def layout(rows):
    prove_rows(rows)
    extras = {k:(h,n) for k,h,n,s in rows if k.startswith(tuple(EXTRA)) or k in HEADS}
    index = [r[:3] for r in rows if r[0].startswith(ev.TARGETS)]
    blocks = {name:batch for w,name,batch in ev.partitions(index)}
    return extras,index,blocks


def check_old(key,raw,plan):
    extras,index,blocks = plan
    require(key in HEADS or key.startswith(tuple(EXTRA)+(ev.ROOT,)), 'Outside the frozen list')
    require(isinstance(raw,str),'Expected legacy key is unreadable')
    if key in extras:
        require((sha(raw),len(raw.encode()))==extras[key], 'Old value changed')
    elif key in blocks:
        ev.verify_block(blocks[key],raw)
    elif key == ev.INDEX:
        require(ev.decode_index(raw)==index,'Legacy pointer changed')
    elif key == ev.PROGRESS:
        require(raw==packed({'date':'2026-12-18','wave':3}), 'Unexpected wave or date')
    else:
        raise ValueError('Outside the frozen list')


def retirement_order(plan):
    extras,index,blocks = plan
    groups = [sorted(set(extras)-set(HEADS)), sorted(blocks), list(HEADS),
              [ev.PROGRESS], [ev.INDEX]]
    require([len(g) for g in groups]==[248,80,4,1,1], 'Incorrect cutover scope')
    return groups


def reconcile_remaining(remaining,groups):
    require(remaining<=set().union(*groups),'Unknown key in frozen scope')
    # Resume after a partial batch, not an arbitrary hole in a later group.
    incomplete = False
    for group in groups:
        live_keys = remaining.intersection(group)
        if incomplete:
            require(len(live_keys)==len(group),'Unexpected removal order')
        if live_keys:
            incomplete = True


def inspect_remaining(kv,remaining,plan):
    for group in retirement_order(plan):
        keys = [k for k in group if k in remaining]
        for start in range(0,len(keys),8):
            batch = keys[start:start+8]
            values = read_many(kv,batch)
            for k in batch:
                check_old(k,values[k],plan)


def writable(day):
    ev.check_window(day)
    require(day > dt.date(2026,12,18),'Reserved UTC budget: do not retire on fourth wave day')


def remove_batch(kv,batch,plan,expected,day):
    writable(day)
    require(0<len(batch)<=8 and len(set(batch))==len(batch),'Unsafe batch')
    require(all(k in HEADS or k.startswith(tuple(EXTRA)+(ev.ROOT,)) for k in batch),
            'Not a frozen finance key')
    require(json.loads(get(kv,SWITCH) or 'null')=={'format':FORMAT},'Cutover disabled')
    require(sha(get(kv,prov.KEY) or '')==expected,'Proof changed during retirement')
    values = read_many(kv,batch)
    for k in batch:
        check_old(k,values[k],plan)
    writable(day)
    response = kv.transport.post(ev.endpoint(kv)+'/bulk/delete',json=batch,
        headers={'Authorization':'Bearer '+kv.api_token},allow_redirects=False,timeout=60)
    require(response.status_code==200,'Retirement response not confirmed; audit before resume')
    obj=response.json()
    result=obj.get('result') or {}
    require(obj.get('success') and result.get('successful_key_count')==len(batch)
            and not result.get('unsuccessful_keys'),'Ambiguous retirement; stop')


def retire(kv,remaining,plan,expected,day):
    writable(day)
    groups = retirement_order(plan)
    reconcile_remaining(remaining,groups)
    inspect_remaining(kv,remaining,plan)
    require(frozen_names(kv)==remaining,'Source inventory changed')
    for group in groups:
        keys = [k for k in group if k in remaining]
        for i in range(0,len(keys),8):
            batch = keys[i:i+8]
            remove_batch(kv,batch,plan,expected,day)
            remaining.difference_update(batch)
        if keys:
            for delay in (0,10,25,40):
                if delay:
                    time.sleep(delay)
                if frozen_names(kv)==remaining:
                    break
            else:
                raise RuntimeError('Removal propagation pending; stop')
            print('Retired verified keys:',len(keys),'remaining:',len(remaining),flush=True)


def verified_base(kv, books):
    pages = current_pages(books)
    require(digest(pages)=='1302c0dea17fccfdd7cbf482d42a5e8bc3cbf432ce5b5616d9aaf4f185c7c381',
            'Frozen dictionary drift')
    return prov.Basis(pages,lambda key:get(kv,key))


def report(kv, proof, books):
    keys={SWITCH,prov.KEY}
    for book in books.values():
        keys.add(book.key)
        keys.update(book.pages)
    require(list_prefix(kv,PREFIX)==keys,'Unexpected V2 keys')
    sizes={}
    for book in books.values():
        require(book.raw==get(kv,book.key),'Live changes during audit, recheck')
        sizes[book.domain]=dict(streams=len(book.rows),points=sum(len(r) for r in book.rows.values()),
            revisions=sum(len(p.get('revisions',[])) for r in book.rows.values() for p in r.values()),
            bytes=len(book.raw.encode())+sum(len(get(kv,k).encode()) for k in book.pages))
    live_bytes=sum(v['bytes'] for v in sizes.values())+len(get(kv,SWITCH).encode())
    require(get(kv,prov.KEY)==proof,'Proof changed during audit')
    require(not frozen_names(kv),'Remaining frozen keys')
    print('Final V2 inventory:',packed(dict(sizes=sizes,liveBytes=live_bytes,
          provenanceBytes=len(proof),totalBytes=live_bytes+len(proof),
          netBytesRetired=OLD_SIZE-len(proof),oldKeys=0)),flush=True)


def recover(kv,key):
    """Read-only lookup. Never reinstate a V1 database or write recovered records."""
    ev.endpoint(kv)
    base=sealed(kv)
    facts=[]
    result=None
    for row,obj in prov.unpack_stream(get(kv,prov.KEY),base):
        facts.append(row)
        if row[0]==key:
            result=obj
    prove_rows(facts)
    if result is None:
        raise KeyError(key)
    return result


def run(kv, mode):
    require(mode in ('audit','stage','retire'),'Unknown operation')
    ev.endpoint(kv)
    today=ev.utcday()
    if mode=='retire':
        writable(today)
    books=live(kv)
    base=verified_base(kv,books)
    proof=get(kv,prov.KEY)
    if proof is None:
        require(mode=='stage','No provenance to verify')
        ev.check_window(today)
        heads,parts=fixed_sources(kv)
        extra,blocks=assemble(kv,heads,parts)
        proof,rows=prov.pack_stream(base,sources(heads,parts,extra,blocks))
        prove_rows(rows)
        require(len(proof)<STAGE_SIZE,'No verified storage saving')
        require(audit_history(proof,base,books)==rows,'Local comparison failed')
        require(set().union(*retirement_order(layout(rows)))==frozen_names(kv),'Changed legacy set')
        require(get(kv,prov.KEY) is None and prov.KEY not in list_prefix(kv,PREFIX),
                'Concurrent provenance staging')
        ev.check_window(today)
        require(kv.put(prov.KEY,proof).get('success'),'Staging unconfirmed, inspect only')
        for delay in (5,15,25,35):
            time.sleep(delay)
            if get(kv,prov.KEY)==proof:
                break
        else:
            raise RuntimeError('Stored proof not yet verified, no removal')
    remote=get(kv,prov.KEY)
    require(proof==remote, 'Remote proof inconsistent')
    rows=audit_history(remote,base,books)
    plan=layout(rows)
    remaining=frozen_names(kv)
    groups=retirement_order(plan)
    reconcile_remaining(remaining,groups)
    print('Verified provenance:',len(rows),'source bytes:',OLD_SIZE,'proof bytes:',len(remote),
          'remaining old keys:',len(remaining),flush=True)
    if remaining and mode!='retire':
        inspect_remaining(kv,remaining,plan)
        print('Staging verified; no removals',flush=True)
        return
    if remaining:
        require(all(book.raw==get(kv,book.key) for book in books.values()),'Concurrent live change')
        retire(kv,remaining,plan,sha(remote),today)
        del books,base
        books=live(kv)
        require(audit_history(get(kv,prov.KEY),verified_base(kv,books),books)==rows,
                'Post-removal evidence discrepancy')
    report(kv,remote,books)

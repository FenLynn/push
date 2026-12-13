"""Opt-in three-step single-copy migration. Never remove or replace legacy data."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.finance_book import Book, DOMAINS, SWITCH, FORMAT, read, put_checked, batches
from core.finance_codec import M,E,V,F,migrate,core_view,funding_view,val_view,resolve
from core.macro_core_kv import MemoryKV, packed, digest, utc_now
from core.valuation_kv import decode as val_decode


def source(kv, domain):
    return {k:json.loads(raw) for k,raw in batches(kv, [M,V,F] if domain=='market' else [E])}


def verify(book, source_data):
    manifest, shards = core_view(book)
    reference=source_data[M if book.domain=='market' else E]
    if len(manifest['series'])!=len(reference['series']):
        raise ValueError('Series count changed')
    for row in reference['series']:
        sid=row['id']
        x=book.rows[sid]
        if len(x)!=row['count']:
            raise ValueError('Changed coverage')
        for field, offset in [('latest',-1),('previous',-2)]:
            if row.get(field):
                d=sorted(x)[offset]
                if dict(resolve(book,d,x[d]),date=d)!=row[field]:
                    raise ValueError('Changed summary: '+sid)
    for part,shard in shards.items():
        for sid,row in shard['series'].items():
            for d,p in row['points'].items():
                if p['date']!=d or 'value' not in p:
                    raise ValueError('Invalid expanded date')
    if book.domain=='market':
        if funding_view(book)['payload']!=source_data[F]['payload']:
            raise ValueError('Changed funding observations')
        val,parts=val_view(book,utc_now()[:4])
        for key,m in val['objects'].items():
            orig=source_data[V]['objects'][key]
            if any(m[k]!=orig[k] for k in ('latest','count','firstDate','lastDate','metrics','frequency')):
                raise ValueError('Changed valuation summary '+key)
    return dict(domain=book.domain,rows=sum(len(r) for r in book.rows.values()),streams=len(book.rows),
                referenced=sum('ref' in p for r in book.rows.values() for p in r.values()),
                revisions=sum(len(p.get('revisions',[])) for r in book.rows.values() for p in r.values()))


def run(kv, mode):
    if read(kv,SWITCH) is not None:
        raise RuntimeError('Already activated. Never reimport over live finance.')
    guards={}
    for domain in DOMAINS:
        print('Checking',domain,flush=True)
        snapshot=source(kv, domain)
        guards[domain]=digest(snapshot)
        def check():
            if digest(source(kv,domain))!=guards[domain] or read(kv,SWITCH) is not None:
                raise RuntimeError('Concurrent change; archive not activated')
        if mode in ('verify','activate'):
            book=Book.load(kv,domain,enabled=False)
            if book.meta.get('legacyDigest')!=guards[domain]:
                raise ValueError('Legacy data advanced. Restage before activation.')
            print(verify(book,snapshot),flush=True)
            check()
            if domain=='market' and mode=='activate':
                # Add exact per-metric counts when resuming a pre-count stage.
                for ident,m in snapshot[V]['objects'].items():
                    spec=book.meta['valuation']['objects'][ident]
                    counts={metric:sum(b['metrics'][metric] for b in m['bounds'].values()) for metric in m['metrics']}
                    if 'counts' in spec and spec['counts']!=counts:
                        raise ValueError('Valuation metric counts changed')
                    spec['counts']=counts
                pages,head,changes=book.plan(book.month)
                if pages or changes:
                    raise ValueError('Observations changed during verification')
                if head!=book.raw:
                    check()
                    if read(kv,book.key)!=book.raw:
                        raise RuntimeError('Concurrent staging change')
                    put_checked(kv,book.key,head)
            continue
        book=migrate(kv,domain,snapshot)
        book.meta['legacyDigest']=guards[domain]
        print(verify(book,snapshot),flush=True)
        # Mandatory bounded rehearsal before issuing the first KV write.
        shadow=MemoryKV()
        preview=book.publish(shadow,bootstrap=True)
        if preview['writtenBytes']>55_000_000 or preview['pages']>90:
            raise ValueError('Exceeds per-domain migration budget')
        rebuilt=Book.load(shadow,domain,enabled=False)
        if book.rows!=rebuilt.rows or book.meta!=rebuilt.meta:
            raise ValueError('Round trip mismatch')
        print('Memory round trip:',preview,flush=True)
        if mode=='stage':
            check()
            if read(kv,book.key) is not None:
                existing=Book.load(kv,domain,enabled=False)
                if existing.meta.get('legacyDigest')!=guards[domain]:
                    raise ValueError('Staged base changed. Stop for manual inspection.')
                if existing.rows!=book.rows or existing.meta!=book.meta:
                    raise ValueError('Staged data disagrees with legacy')
            else:
                for key,value in batches(kv,rebuilt.pages,4):
                    if value is not None and value!=shadow.values[key]:
                        raise ValueError('Staging collision')
                    if value is None:
                        put_checked(kv,key,shadow.values[key])
                check()
                put_checked(kv,book.key,shadow.values[book.key])
            remote=Book.load(kv,domain,enabled=False)
            if remote.rows!=book.rows or remote.meta!=book.meta:
                raise ValueError('Staged readback mismatch')
            print(domain,'KV readback verified',flush=True)
        check()
    if mode=='activate':
        for domain in DOMAINS:
            if digest(source(kv,domain))!=guards[domain]:
                raise RuntimeError('Changed before activation')
        if read(kv,SWITCH) is not None:
            raise RuntimeError('Concurrent activation')
        put_checked(kv,SWITCH,packed({'format':FORMAT}))
        print('Verified single-copy archive activated',flush=True)


if __name__=='__main__':
    from dotenv import load_dotenv
    from core.kv_client import CloudflareKVClient
    parser=argparse.ArgumentParser()
    parser.add_argument('--mode',choices=('dry','stage','verify','activate'),default='dry')
    load_dotenv()
    run(CloudflareKVClient(timeout_seconds=65,direct=True),parser.parse_args().mode)

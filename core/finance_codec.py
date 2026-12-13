"""Lossless conversion between existing finance contracts and canonical facts."""
from collections import defaultdict
import copy
import json
from core.finance_book import Book, batches, sha, encode, decode
from core.macro_core_kv import digest, packed
from core.valuation_kv import decode as unpack_valuation, encode as pack_valuation

M = 'dashboard:macro-core:v1'
E = 'dashboard:estate-core:v1'
V = 'dashboard:valuation:v1'
F = 'dashboard:funding:v1'
CORE = 'finance.kvcore.'
FUND = 'finance.fundflow.all.'
VAL = 'finance.kvvaluation.'
ALIAS = {
    CORE+'crossborder.cn_10y': CORE+'bond.y10',
    CORE+'marketreview.bond_10y': CORE+'bond.y10',
    CORE+'marketpe.sh_close': CORE+'margin.sh_close',
}
PE = {CORE+'marketpe.pe': ('sh000001','pe')}
for code in ('sh000300','sh000016','sh000688','sh000905','sh000852','sz399006'):
    for metric in ('weighted_pe','median_pe'):
        PE[CORE+'marketreview.'+('' if code=='sh000300' else code+'_')+metric] = (code,metric)


def without(d, *keys):
    return {k:v for k,v in d.items() if k not in keys}


def target(sid):
    if sid in ALIAS:
        return ALIAS[sid], None
    if sid in PE:
        code, metric = PE[sid]
        return VAL+'legu_monthly.'+code, metric
    if sid in (CORE+'margin.margin_balance', CORE+'margin.margin_buy'):
        return FUND+sid.split('.')[-1], None
    return None, None


def link(book):
    # Aliases are explicit contracts, never guessed by correlation or labels.
    for sid, points in book.rows.items():
        owner, field = target(sid)
        if not owner:
            continue
        meta = book.meta.get('core',{}).get('series',{})
        if sid in meta and owner in meta:
            if any(meta[sid][k]!=meta[owner][k] for k in ('frequency','unit')):
                raise ValueError('Incompatible alias contract: '+sid)
        source = book.rows.get(owner, {})
        for d, p in list(points.items()):
            if d not in source:
                if sid in ALIAS or 'ref' in p:
                    raise ValueError('Missing canonical date: '+sid+' '+d)
                continue  # Independent earlier history is retained.
            v = source[d]['value']
            if field:
                v = v[field]
            if 'value' in p and p['value'] != v:
                raise ValueError('Conflicting overlapping series: '+sid+' '+d)
            if 'ref' in p and p['ref']!=[owner,field]:
                raise ValueError('Unexpected finance owner: '+sid)
            if 'ref' not in p:
                points[d] = dict(without(p, 'value'), ref=[owner, field])


def resolve(book, date, point):
    if 'ref' not in point:
        return point
    sid, field = point['ref']
    v = book.rows[sid][date]['value']
    return dict(without(point, 'ref'), value=v[field] if field else v)


def import_core(book, manifest, parts):
    meta = without(manifest, 'series','parts','revision','parentRevision','landLedgers')
    meta['series'] = {m['id']: without(m,'latest','previous','firstDate','count') for m in manifest['series']}
    book.meta['core'] = meta
    for shard in parts:
        for sid, series in shard['series'].items():
            dst = book.rows[sid]
            if sid not in meta['series'] or any(series[f]!=meta['series'][sid][f] for f in ('unit','frequency')):
                raise ValueError('Series contract mismatch')
            for date, point in series['points'].items():
                if date in dst or date!=point['date'] or not date.startswith(str(shard['year'])):
                    raise ValueError('Invalid or repeated macro observation')
                dst[date] = without(point, 'date')
    for row in manifest['series']:
        sid = row['id']
        values = book.rows[sid]
        if len(values)!=row['count'] or (values and (max(values)!=row['latest']['date']
                or values[max(values)]['value']!=row['latest']['value'])):
            raise ValueError('Incomplete macro import: '+sid)


def import_funding(book, snapshot):
    payload = snapshot['payload']
    if digest(payload)!=snapshot['revision']:
        raise ValueError('Incorrect funding checksum')
    book.meta['funding'] = dict(without(payload,'series'), generatedAt=snapshot['generatedAt'],
                              series={row['id']:without(row,'points') for row in payload['series']})
    for row in payload['series']:
        target_rows = book.rows[row['id']]
        for d,v in row['points']:
            if d in target_rows:
                raise ValueError('Duplicate funding day')
            target_rows[d] = {'value':v}


def import_val(book, manifest, parts):
    book.meta['valuation'] = dict(without(manifest,'parts','objects','retired','revision','parentRevision'),
        objects={key:without(m,'latest','bounds') for key,m in manifest['objects'].items()})
    for part in parts:
        source = part['source']
        for code, data in part['objects'].items():
            body = unpack_valuation(data)
            sid = VAL+source+'.'+code
            stream = book.rows[sid]
            revisions = defaultdict(list)
            for revision in body['revisions']:
                revisions[revision['date']].append(revision)
            if any(len(col)!=len(body['dates']) for col in body['columns'].values()):
                raise ValueError('Misaligned valuation series')
            for i,d in enumerate(body['dates']):
                if d in stream:
                    raise ValueError('Duplicate valuation day')
                point = {'value':{metric:col[i] for metric,col in body['columns'].items()}}
                if d in revisions:
                    point['revisions'] = revisions.pop(d)
                stream[d] = point
            if revisions:
                # Corrections to retired moving monthly snapshots are still evidence.
                book.meta.setdefault('withdrawnVal', {})[source+':'+code+':'+part['period']] = dict(revisions)
    for ident,m in manifest['objects'].items():
        book.meta['valuation']['objects'][ident]['counts'] = {
            metric:sum(b['metrics'][metric] for b in m['bounds'].values()) for metric in m['metrics']}
        values = book.rows[VAL+ident.replace(':','.')]
        if len(values)!=m['count'] or max(values)!=m['latest']['date'] or values[max(values)]['value']!=m['latest']['values']:
            raise ValueError('Incomplete valuation import: '+ident)
        for metric,total in book.meta['valuation']['objects'][ident]['counts'].items():
            if total!=sum(row['value'][metric] is not None for row in values.values()):
                raise ValueError('Metric count changed: '+ident+' '+metric)
    unify_pe(book)


def unify_pe(book):
    for sid in list(book.rows):
        if not sid.startswith(VAL+'legu_observed.'):
            continue
        base = sid.replace('.legu_observed.', '.legu_monthly.')
        for d,p in list(book.rows[sid].items()):
            if d in book.rows[base]:
                if p['value']!=book.rows[base][d]['value']:
                    raise ValueError('Conflicting Legu observations')
                book.rows[sid][d] = dict(without(p,'value'), ref=[base,None])


def import_land(book, manifest, texts):
    from core.chengdu_land import decode_ledger, hash_data
    for year, ref in manifest.get('landLedgers',{}).items():
        body = decode_ledger(texts[ref['key']])
        if hash_data(body)!=ref['hash'] or len(body['notices'])!=ref['notices']:
            raise ValueError('Land ledger mismatch')
        book.rows['estate.ledger.land.'+year].update({i:{'value':n} for i,n in body['notices'].items()})


def fetch_parts(kv, manifest):
    refs = {r['key']:r for r in manifest['parts'].values()}
    if len(refs)!=len(manifest['parts']):
        raise ValueError('Duplicate part reference')
    for key, raw in batches(kv, refs, 20):
        if not raw or sha(raw)!=refs[key]['hash']:
            raise ValueError('Invalid archive part')
        yield json.loads(raw)


def migrate(kv, domain, manifests):
    book = Book(domain)
    m = manifests[M if domain=='market' else E]
    import_core(book,m,fetch_parts(kv,m))
    if domain=='estate':
        import_land(book,m,dict(batches(kv,[r['key'] for r in m.get('landLedgers',{}).values()])))
    else:
        import_funding(book,manifests[F])
        import_val(book,manifests[V],fetch_parts(kv,manifests[V]))
    link(book)
    return book

def core_view(book):
    """Reconstruct the legacy shape in RAM only, for unchanged parsers."""
    meta = book.meta['core']
    manifest = dict(meta, series=[], parts={})
    shards = {}
    for sid, spec in sorted(meta['series'].items()):
        items = book.rows[sid]
        dates = sorted(items)
        def point(d):
            return dict(resolve(book, d, items[d]), date=d)
        manifest['series'].append(dict(spec, firstDate=dates[0] if dates else None, count=len(dates),
            latest=point(dates[-1]) if dates else None, previous=point(dates[-2]) if len(dates)>1 else None))
        group = spec['group']
        for d in dates:
            year = d[:4]
            part = group+':'+year
            if part not in shards:
                shards[part] = dict(version=1, group=group, year=year, series={})
            series = shards[part]['series']
            if sid not in series:
                series[sid] = dict(spec, points={})
            series[sid]['points'][d] = point(d)
    return manifest, shards


def funding_view(book):
    info = book.meta['funding']
    series = [dict(spec,points=[[d,r['value']] for d,r in sorted(book.rows[sid].items())])
              for sid,spec in sorted(info['series'].items())]
    payload = dict(without(info,'generatedAt'),series=series)
    return dict(generatedAt=info['generatedAt'],payload=payload,revision=digest(payload))


def val_view(book, year):
    manifest = dict(book.meta['valuation'], objects={}, parts={}, retired=[])
    parts = {}
    for ident,spec in book.meta['valuation']['objects'].items():
        source,code = ident.split(':')
        sid = VAL+source+'.'+code
        groups = defaultdict(list)
        for d in sorted(book.rows[sid]):
            if book.rows[sid][d].get('inactive'):
                continue
            groups[d[:4] if d[:4]<year else d[:7]].append(d)
        bounds = {}
        for period,dates in groups.items():
            pk = source+':'+period
            part = parts.setdefault(pk,dict(version=1,format=manifest['format'],source=source,period=period,objects={}))
            rows = [resolve(book,d,book.rows[sid][d]) for d in dates]
            columns = {m:[r['value'][m] for r in rows] for m in spec['metrics']}
            revisions = [v for r in rows for v in r.get('revisions',[])]
            part['objects'][code] = pack_valuation(dict(dates=dates,columns=columns,revisions=revisions))
            bounds[period] = dict(first=dates[0],last=dates[-1],count=len(dates),
                                  metrics={m:sum(v is not None for v in col) for m,col in columns.items()})
        last = max(b['last'] for b in bounds.values())
        manifest['objects'][ident] = dict(spec,bounds=bounds, count=sum(b['count'] for b in bounds.values()),
            firstDate=min(b['first'] for b in bounds.values()),lastDate=last,
            latest=dict(date=last,values=resolve(book,last,book.rows[sid][last])['value']))
    return manifest, parts

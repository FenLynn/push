"""V1 parser views exist only inside the Action. Only Book writes remote KV."""
import json
from core.finance_book import Book, sha
from core.finance_codec import (M,E,V,F,CORE,FUND,VAL,ALIAS,PE,core_view,val_view,
    funding_view,import_val,import_core,import_land,link,resolve,without)
from core.macro_core_kv import MemoryKV, packed, digest, utc_now


def same(a,b):
    def identity(point):
        # Retain the original evidence; an optional display name is not a
        # revision. Do not normalize other providers, dates or query strings.
        result = without(point, 'firstSeenAt', 'collectedAt', 'releaseKey')
        url = result.get('sourceUrl') or ''
        if url and not (a.get('sourceName') and b.get('sourceName')):
            result.pop('sourceName', None)
        if result.get('schema') == 'nbs-house-price-tables-v2':
            legacy = 'https://www.stats.gov.cn/sj/zxfbhjd/'
            if url.startswith(legacy):
                result['sourceUrl'] = 'https://www.stats.gov.cn/sj/zxfb/' + url[len(legacy):]
        return result
    return identity(a) == identity(b)


def reconcile(book, updated):
    """Preserve provenance of unchanged observations; reject missing dates."""
    for section,field in (('core','series'),('valuation','objects')):
        if section not in updated.meta:
            continue
        old=book.meta.get(section,{}).get(field,{})
        new=updated.meta[section][field]
        if old.keys()-new.keys():
            raise ValueError('Refusing removal of catalog entries')
    if 'withdrawnVal' in updated.meta:
        retained = dict(book.meta.get('withdrawnVal',{}))
        for key,dates in updated.meta['withdrawnVal'].items():
            prior = dict(retained.get(key,{}))
            for d,chain in dates.items():
                if d in prior and chain[:len(prior[d])]!=prior[d]:
                    raise ValueError('Withdrawn valuation chain changed')
                prior[d]=chain
            retained[key]=prior
        updated.meta['withdrawnVal']=retained
    for sid, series in updated.rows.items():
        old = book.rows.get(sid,{})
        for date, prev in old.items():
            if date not in series:
                if sid.startswith(VAL+'legu_monthly.'):
                    series[date] = dict(prev,inactive=True)
                elif not sid.startswith('estate.kvcore.estate_chengdu_land.'):
                    raise ValueError('Attempted loss of '+sid+' '+date)
                continue
            p = series[date]
            if sid.startswith(('finance.kvcore.', 'estate.kvcore.')):
                original = resolve(book,date,prev)
                if same(original,p):
                    series[date] = prev
                elif original.get('revisions') and p.get('revisions',[])[:len(original['revisions'])]!=original['revisions']:
                    raise ValueError('Revision chain truncated')
            elif sid.startswith('estate.ledger.'):
                if p['value']==prev['value']:
                    series[date]=prev
                else:
                    series[date]=dict(p, revisions=prev.get('revisions',[])+[prev['value']])
            elif sid.startswith(VAL):
                if prev.get('revisions') and not prev.get('inactive') and p.get('revisions',[])[:len(prev['revisions'])]!=prev['revisions']:
                    raise ValueError('Valuation revision chain truncated')
                old_values=resolve(book,date,prev)['value']
                values=resolve(updated,date,p)['value']
                if any(v is not None and values.get(m) is None for m,v in old_values.items()):
                    raise ValueError('Valuation would replace an observed value with a gap')
    # The parser view contains resolved copies of aliases. Compare every copy
    # against the SAME pre-update owners before installing any corrected rows.
    # Otherwise an earlier owner revision makes an unchanged alias look like a
    # conflicting independent observation (e.g. noon quote -> closing price).
    book.rows.update(updated.rows)
    book.meta.update(updated.meta)


def refresh_aliases(book):
    # The public margin series uses the official aggregate for overlapping
    # dates only. A former secondary reading remains an attributed revision.
    for metric in ('margin_balance','margin_buy'):
        sid,owner=CORE+'margin.'+metric,FUND+metric
        if sid not in book.rows or owner not in book.rows:
            continue
        for d,p in book.rows[owner].items():
            if d in book.before.get(owner,{}):
                continue
            prior=book.rows[sid].get(d)
            if prior and 'ref' in prior:
                continue
            now=book.meta['funding']['generatedAt']
            if prior and prior['value']!=p['value'] and prior.get('quality')!='secondary':
                raise ValueError('Unresolved funding source conflict: '+sid+' '+d)
            fact=dict(ref=[owner,None],quality='derived',schema='exchange-combined-daily',
                      sourceUrl='kv:'+owner,sourceName='沪深交易所既有KV同日真实合计',
                      collectedAt=now,firstSeenAt=(prior or {}).get('firstSeenAt',now))
            if prior:
                history=prior.get('revisions',[])
                if prior['value']!=p['value']:
                    history=history+[dict(without(prior,'revisions'),date=d)]
                if history:
                    fact['revisions']=history
            book.rows[sid][d]=fact
    for sid,owner in ALIAS.items():
        if sid not in book.rows or owner not in book.rows:
            continue
        for date,row in book.rows[owner].items():
            if date not in book.rows[sid] and date not in book.before.get(owner,{}):
                book.rows[sid][date]=dict(without(row,'value','revisions'),ref=[owner,None])
            elif sid == CORE+'marketpe.sh_close':
                # A V2 alias may still cite the superseded intraday evidence.
                # Advance only a proven reference to this exact provider's
                # previous revision. Independent legacy citations stay intact.
                ref = book.rows[sid].get(date, {})
                if (ref.get('ref') == [owner,None] and row.get('collectedAt')
                        and str(row.get('releaseKey')).startswith('evidence:sha256:')
                        and ref.get('releaseKey') != row['releaseKey']
                        and row.get('sourceUrl') and all(ref.get(k) == row.get(k)
                            for k in ('sourceUrl','schema','quality'))
                        and any(r.get('releaseKey') == ref.get('releaseKey')
                                and r.get('collectedAt') == ref.get('collectedAt')
                                and r.get('sourceUrl') == row['sourceUrl']
                                for r in row.get('revisions', []))):
                    book.rows[sid][date] = dict(ref,releaseKey=row['releaseKey'],
                                                 collectedAt=row['collectedAt'])
    # A regular monthly view must follow its own provider, not observed/daily PE.
    for sid,(symbol,metric) in PE.items():
        owner=VAL+'legu_monthly.'+symbol
        if sid not in book.rows or owner not in book.rows:
            continue
        rows=book.rows[sid]
        latest=max(rows,default='')
        for d,r in book.rows[owner].items():
            if d>latest and d not in book.before.get(owner,{}) and not r.get('inactive') and r['value'][metric] is not None:
                rows[d]=dict(ref=[owner,metric], quality='secondary', schema='legu-monthly',
                             observationStatus='source-monthly-snapshot',collectedAt=book.meta['valuation']['generatedAt'],
                             sourceUrl=book.meta['valuation']['objects']['legu_monthly:'+symbol]['sourceUrl'])
    for sid in list(book.rows):
        if not sid.startswith(VAL+'legu_observed.'):
            continue
        canonical=sid.replace('.legu_observed.', '.legu_monthly.')
        for d,p in list(book.rows[sid].items()):
            owner=book.rows.get(canonical,{}).get(d)
            if owner and p.get('value')==owner.get('value') and 'value' in p:
                book.rows[sid][d]=dict(without(p,'value'),ref=[canonical,None])
    link(book)


def semantic(value):
    # Poll timestamps/retry generations alone do not justify publishing a head.
    if isinstance(value,dict):
        return {k:semantic(v) for k,v in value.items()
                if k not in ('checkedAt','generatedAt','lastSuccessAt','generation','updatedAt')}
    if isinstance(value,list):
        return [semantic(v) for v in value]
    return value


class LiveView(MemoryKV):
    def __init__(self, remote, key, now):
        super().__init__()
        self.remote, self.key = remote,key
        self.book = book = Book.load(remote, 'estate' if key==E else 'market')
        if key==V:
            manifest, parts = val_view(book, now[:4])
            for part, value in parts.items():
                self.register(manifest,part,value,'valuation:history:v1:',('period','source'))
        else:
            manifest, parts = core_view(book)
            for part,value in parts.items():
                self.register(manifest,part,value,('estate' if key==E else 'macro')+':core:v1:year:',('year','group'))
            if key==M:
                self.values[F] = packed(funding_view(book))
            if key==E:
                from core.chengdu_land import encode_ledger,SCHEMA
                for sid,rows in book.rows.items():
                    if not sid.startswith('estate.ledger.land.'):
                        continue
                    year=sid.split('.')[-1]
                    raw=encode_ledger(dict(schema=SCHEMA,year=year,notices={d:p['value'] for d,p in rows.items()}))
                    checksum=json.loads(raw)['sha256']
                    k='estate:chengdu-land:v1:'+year+':'+checksum
                    self.values[k]=raw
                    manifest.setdefault('landLedgers',{})[year]=dict(key=k,hash=checksum,notices=len(rows),schema=SCHEMA)
        manifest['revision']=digest(manifest)
        self.values[key]=packed(manifest)

    def register(self, manifest, part, obj, prefix, fields):
        raw=packed(obj)
        checksum=sha(raw)
        key=prefix+part+':'+checksum
        self.values[key]=raw
        ref=dict(key=key, hash=checksum, **{k:obj[k] for k in fields})
        if self.key==V:
            ref['bytes']=len(raw.encode())
        manifest['parts'][part]=ref

    def put(self,key,value):
        if key==self.key:
            manifest=json.loads(value)
            updated=Book(self.book.domain)
            parts=(json.loads(self.values[ref['key']]) for ref in manifest['parts'].values())
            if key==V:
                import_val(updated,manifest,parts)
            else:
                import_core(updated,manifest,parts)
                if key==E:
                    import_land(updated,manifest,self.values)
            prior=semantic(self.book.meta)
            reconcile(self.book,updated)
            if key!=E:
                refresh_aliases(self.book)
            if self.book.rows==self.book.before and semantic(self.book.meta)==prior:
                return super().put(key,value)
            result=self.book.publish(self.remote)
            print('Finance delta:',packed(result),flush=True)
        return super().put(key,value)

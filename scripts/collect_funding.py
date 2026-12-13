"""Incremental, single-owner exchange data. No secondary snapshot or SQL."""
import argparse
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
from core.finance_book import Book, utc_now
from core.finance_codec import FUND
from core.finance_funding import ETF_NAMES, PublicFundingClient, derive_observations
from core.finance_runtime import refresh_aliases
from core.kv_client import CloudflareKVClient


def collect(book, client, through, budget=8):
    info = book.meta['funding']
    trade = book.rows[FUND+'trading_day']
    if not trade or not 1 <= budget <= 80:
        raise ValueError('Existing trading calendar and bounded budget required')
    start = (dt.date.fromisoformat(max(trade)) - dt.timedelta(days=54)).isoformat()
    dates = client.margin_calendar(start, through)
    days = sorted(d for d in dates if start<=d<=through)
    if not days or set(d for d in trade if start<=d<=through)-set(days):
        raise ValueError('Incomplete exchange calendar; cannot infer daily changes')
    missing = [d for d in days if d not in trade]
    if len(missing)>budget:
        days = [d for d in days if d<=missing[budget-1]]
    raw = {'margin_sh':{d:dates[d] for d in days}}
    errors = []
    def point(metric,d):
        return book.rows.get(FUND+metric,{}).get(d,{}).get('value')
    for market in ('etf_sh','etf_sz','cap','margin_sz'):
        table = raw[market] = {}
        for d in days:
            if market=='cap':
                prior = {k:point('sse_'+k,d) for k in ('total','float','turnover')}
            elif market=='margin_sz':
                prior = {'balance':point('margin_balance',d),'buy':point('margin_buy',d)}
            else:
                prior = {c:point('etf_'+c+'_shares',d) for c in ETF_NAMES
                         if (c=='159919')==(market=='etf_sz')}
            complete = all(v is not None for v in prior.values())
            if complete and market!='margin_sz':
                table[d] = prior
            if d in days[-3:] or not complete:
                try:
                    table[d] = client.day(market,d)
                except (ValueError,RuntimeError,KeyError,IndexError):
                    errors.append((market,d))
    for c in ETF_NAMES:
        try:
            raw['nav_'+c] = client.nav(c,days[0],days[-1])
        except (ValueError,RuntimeError,KeyError):
            errors.append(('nav_'+c,days[-1]))
    values,_ = derive_observations(raw)
    # Recompute windows only where every session has an actual observation.
    for i,d in enumerate(days):
        if i and d in values.get('margin_balance',{}):
            prev = values['margin_balance'].get(days[i-1], point('margin_balance',days[i-1]))
            if prev is not None:
                values.setdefault('margin_net',{})[d] = values['margin_balance'][d]-prev
        for base in ['margin_net','basket_flow',*['etf_'+c+'_flow' for c in ETF_NAMES]]:
            for n in (5,20):
                if i+1<n:
                    continue
                sample = [values.get(base,{}).get(t,point(base,t)) for t in days[i+1-n:i+1]]
                if None not in sample:
                    values.setdefault(base+'_'+str(n)+'d',{})[d] = sum(sample)
    now = utc_now()
    changed = 0
    for metric,items in values.items():
        if FUND+metric not in info['series']:
            raise ValueError('Unexpected funding metric: '+metric)
        dst = book.rows[FUND+metric]
        for d,v in items.items():
            old = dst.get(d)
            if old and old['value']==v:
                continue
            row = {'value':v,'collectedAt':now}
            if old:
                row['revisions'] = old.get('revisions',[])+[{k:x for k,x in old.items() if k!='revisions'}]
            dst[d] = row
            changed += 1
    if changed:
        info.update(through=max(trade),tradingDays=len(trade),generatedAt=now)
        coverage = info['coverage']
        for source,metric in [('cap','sse_total'),('margin_sz','margin_balance'),
                              ('etf_sh','etf_510050_shares'),('etf_sz','etf_159919_shares')]:
            coverage[source] = len(book.rows[FUND+metric])
        for c in ETF_NAMES:
            coverage['nav_'+c] = len(book.rows[FUND+'etf_'+c+'_aum'])
        refresh_aliases(book)
    return changed,errors


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--through',default=(dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()-dt.timedelta(days=1)).isoformat())
    p.add_argument('--budget',type=int,default=8)
    p.add_argument('--dry-run',action='store_true')
    args=p.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1]/'.env')
    kv=CloudflareKVClient(timeout_seconds=60,direct=True)
    book=Book.load(kv,'market')
    changed,errors=collect(book,PublicFundingClient(),args.through,args.budget)
    if changed and not args.dry_run:
        print(book.publish(kv))
    print('Funding changes:',changed,'source gaps:',errors)
    return int(bool(errors))


if __name__=='__main__':
    raise SystemExit(main())

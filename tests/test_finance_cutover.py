"""Pure in-memory cutover tests: do not touch a production namespace."""
import datetime as dt
import json
import unittest
from unittest.mock import Mock,patch

from core import finance_cutover as c
from core import finance_provenance as p
from core.finance_book import columns,sha,SWITCH,FORMAT
from core.finance_codec import F
from core.macro_core_kv import packed
from core.valuation_kv import encode
from core.chengdu_land import encode_ledger,SCHEMA


class CutoverTest(unittest.TestCase):
    def setUp(self):
        self.d='2026-12-07'
        page=packed({
            'finance.kvcore.x.test':columns({self.d:{'value':7.0,'unit':'%'}}),
            'finance.kvvaluation.src.000001':columns({self.d:{'value':{'pb':1.2}}}),
            'estate.ledger.land.2026':columns({'a':{'value':{'name':'甲'}}})})
        self.key=p.PREFIX+'market:0000-00:x0'
        self.base=p.Basis({self.key:sha(page)},lambda _:page)

    def test_exact_restore_of_originals_and_decoded_ledgers(self):
        d=self.d
        text=('中文,🔥0,'*500+'\n')*40
        doc=dict(group='x',text=text,records=[dict(metric='test',date=d,value=7.0,unit='%')])
        year={'series':{'finance.kvcore.x.test':{'points':{
            d:dict(date=d,value=7.0,sourceUrl='A',revisions=[{'value':7},{'value':3}]),
            '2026-12-08':{'value':None}}}}}
        funding=dict(generatedAt='first',revision='second',payload=dict(series=[
            dict(id='finance.kvcore.x.test',points=[[d,7.0],['2026-12-09',8]])]))
        body=dict(dates=[d],columns={'pb':[1.2]},revisions=[{'date':d,'before':{'pb':1.0}}])
        val=packed(dict(source='src',period='2026-12',objects={'000001':encode(body)}))
        land=encode_ledger(dict(schema=SCHEMA,year='2026',notices={'a':{'name':'甲'},'b':{'name':'乙'}}))
        docs=[('macro:core:v1:year:x',packed(year)),('macro:core:v1:release:x',packed(doc)),
              ('macro:core:v1:release:y',packed(dict(doc,url='another',text=text+'!'))),
              (F,p.ordered(funding)),(p.VAL_PREFIX+'src:2026-12:'+sha(val),val),
              (p.LAND_PREFIX+'2026:'+json.loads(land)['sha256'],land)]
        value,rows=p.pack_stream(self.base,docs)
        out=list(p.unpack_stream(value,self.base))
        self.assertEqual(sorted(r for r,obj in out),rows)
        for (key,raw),(row,obj) in zip(docs,out,strict=True):
            self.assertEqual(row[0],key)
            self.assertEqual(p.canonical(key,raw),obj)
        self.assertEqual(out[0][1],year)
        self.assertEqual(out[4][1]['objects']['000001'],body)
        self.assertLess(len(value),len(text)//2)

    def test_bad_dictionary_and_corruption(self):
        v,_=p.pack_stream(self.base,[(F,p.ordered({'payload':{'series':[]}}))])
        with self.assertRaises(ValueError):
            list(p.unpack_stream(v,p.Basis({},None)))
        with self.assertRaises(ValueError):
            list(p.unpack_stream(v[:-24],self.base))
        with self.assertRaises(ValueError):
            p.Basis({self.key:'wrong'},lambda _:'{}')
        with self.assertRaises(ValueError):
            p.Basis({p.PREFIX+'market':'wrong'},lambda _:'{}')

    def test_deltas_distinguish_null_missing_and_precision(self):
        old={'a':None,'v':1,'time':'noon'}
        for new in [old,{'v':1.0},{'a':None,'v':-0.0},{}]:
            self.assertEqual(packed(p.apply_delta(old,p.delta(old,new))),packed(new))
        self.assertIsNone(p.delta(old,old))
        self.assertEqual(p.delta(old,dict(old,time='evening')),[[],{'time':'evening'}])

    def test_refuse_unrelated_keys_and_bad_resume_order(self):
        groups=[['part1','part2'],['block'],['head'],['index']]
        for names in [{'part1','head','index'},{'other'},{'head'}]:
            with self.assertRaises(ValueError):
                c.reconcile_remaining(names,groups)
        for names in [{'part1','block','head','index'},{'index'},set()]:
            c.reconcile_remaining(names,groups)
        with self.assertRaises(ValueError):
            c.check_old('live','value',({},[],{}))

    def test_utc_allowance(self):
        with patch.object(c.ev,'utcday',return_value=dt.date(2026,12,18)):
            with self.assertRaises(ValueError):
                c.writable(dt.date(2026,12,18))
        with patch.object(c.ev,'utcday',return_value=dt.date(2026,12,19)):
            c.writable(dt.date(2026,12,19))
        with patch.object(c.ev,'utcday',return_value=dt.date(2026,12,22)):
            with self.assertRaises(ValueError):
                c.writable(dt.date(2026,12,22))

    def test_proof_drift_changed_original_and_partial_response_stop(self):
        kv=Mock(api_token='unit-test')
        day=dt.date(2026,12,19)
        plan=({F:(sha('data'),4)},[],{})
        with patch.object(c.ev,'utcday',return_value=day),patch.object(c.ev,'endpoint',return_value='https://example.invalid'), \
                patch.object(c,'get') as read,patch.object(c,'read_many') as multi:
            read.side_effect=lambda kv,k:packed({'format':FORMAT}) if k==SWITCH else 'proof'
            with self.assertRaisesRegex(ValueError,'Proof changed'):
                c.remove_batch(kv,[F],plan,'bad',day)
            multi.return_value={F:'wrong'}
            with self.assertRaisesRegex(ValueError,'Old value'):
                c.remove_batch(kv,[F],plan,sha('proof'),day)
            kv.transport.post.assert_not_called()
            multi.return_value={F:'data'}
            response=kv.transport.post.return_value
            response.status_code=200
            response.json.return_value=dict(success=True,result={'successful_key_count':0})
            with self.assertRaisesRegex(ValueError,'Ambiguous'):
                c.remove_batch(kv,[F],plan,sha('proof'),day)
            kv.transport.post.assert_called_once()
            response.json.return_value=dict(success=True,result={'successful_key_count':1})
            c.remove_batch(kv,[F],plan,sha('proof'),day)
            self.assertEqual(kv.transport.post.call_count,2)
            self.assertEqual(kv.transport.post.call_args.kwargs['json'],[F])

    def test_live_key_rejected_even_with_poisoned_plan(self):
        kv=Mock()
        with patch.object(c,'writable'):
            for k in (SWITCH,p.KEY,self.key,'unrelated'):
                bad=({k:(sha('data'),4)},[],{})
                with self.assertRaisesRegex(ValueError,'Not a frozen'):
                    c.remove_batch(kv,[k],bad,sha('proof'),dt.date(2026,12,19))
        kv.transport.post.assert_not_called()

    def test_resume_finishes_only_remaining_keys_in_order(self):
        groups=[[str(i) for i in range(10)],['old-block'],['old-head'],['permit'],['index']]
        actual=set().union(*groups)
        calls=[]
        def remove(kv,keys,plan,expected,day):
            self.assertLessEqual(len(keys),8)
            self.assertTrue(actual.issuperset(keys))
            calls.extend(keys)
            actual.difference_update(keys)
            if len(calls)==8:
                raise RuntimeError('lost response')
        with patch.object(c,'retirement_order',return_value=groups), patch.object(c,'writable'), \
                patch.object(c,'inspect_remaining'),patch.object(c,'frozen_names',side_effect=lambda kv:actual.copy()), \
                patch.object(c,'remove_batch',side_effect=remove):
            with self.assertRaisesRegex(RuntimeError,'lost response'):
                c.retire(None,actual.copy(),None,None,None)
            c.retire(None,actual.copy(),None,None,None)
            self.assertFalse(actual)
            self.assertEqual(calls,sum(groups,[]))

    def test_prior_chain_required(self):
        book=Mock(rows={'a':{self.d:{'value':1}}})
        with self.assertRaisesRegex(ValueError,'prefix missing'):
            c.match(book,'a',self.d,{'value':1,'revisions':[{'value':2}]},c.Counter(),True)
        with self.assertRaisesRegex(ValueError,'Missing live date'):
            c.match(book,'a','2000-01-01',{'value':3},c.Counter(),True)
        with self.assertRaisesRegex(ValueError,'Unexplained active value'):
            c.match(book,'a',self.d,{'value':3},c.Counter(),True)
        with self.assertRaises(ValueError):
            c.prove_rows([])

import json
import unittest
from core.finance_book import Book, PREFIX, SWITCH, FORMAT, decode
from core.finance_codec import CORE, FUND, link, resolve
from core.finance_runtime import reconcile
from core.kv_client import CloudflareKVClient
from core.macro_core_kv import MemoryKV,packed


class SingleArchiveTests(unittest.TestCase):
    sid = CORE+'bond.y10'

    def setUp(self):
        self.kv=MemoryKV()
        self.kv.values[SWITCH]=packed({'format':FORMAT})
        b=Book('market')
        b.rows[self.sid]={str(i):{'value':i} for i in range(6)}
        b.publish(self.kv,bootstrap=True,month='2026-11')
        self.kv.writes.clear()

    def load(self):
        return Book.load(self.kv,'market')

    def test_real_writer_repeated_payload_then_a_b_a(self):
        from core.macro_core_kv import MacroKVArchive
        kv=MemoryKV()
        kv.finance_remote=True
        kv.values[SWITCH]=packed({'format':FORMAT})
        book=Book('market')
        book.meta['core']=dict(version=1,storage='kv',series={},documents={},sources={})
        book.meta['funding']=dict(version=1,series={},generatedAt='2026-12-01')
        book.publish(kv,bootstrap=True)
        sid=CORE+'creditstructure.total'
        for n,v in enumerate([10,10,12,10]):
            kv.writes.clear()
            archive=MacroKVArchive(kv,'2026-12-0'+str(n+1)+'T12:00:00+00:00')
            archive.ingest(dict(group='creditstructure',schema='official',url='https://example.org/1',
                source='official',text=str(n)*150000,publishedDate='2026-11-30',
                records=[dict(metric='total',label='total',frequency='monthly',date='2026-10-31',value=v,unit='CNY')]))
            archive.source_status('creditstructure')
            archive.publish()
            self.assertEqual(kv.writes, [] if n==1 else [book.key])
        saved=Book.load(kv,'market')
        point=saved.rows[sid]['2026-10-31']
        self.assertEqual(point['value'],10)
        self.assertEqual([p['value'] for p in point['revisions']],[10,12])
        self.assertEqual(set(kv.values),{SWITCH,book.key})

    def test_idempotent_and_incremental(self):
        b=self.load()
        self.assertEqual(b.publish(self.kv,month='2026-11')['writtenBytes'],0)
        b.rows[self.sid]['6']={'value':0}
        b.publish(self.kv,month='2026-11')
        self.assertEqual(self.kv.writes,[b.key])
        self.assertEqual(self.load().rows,b.rows)

    def test_cold_correction_only_appends_changed_fields(self):
        b=self.load()
        b.rows[self.sid]['0']={'value':8,'revisions':[{'value':0}]}
        b.publish(self.kv,month='2026-11')
        hot=decode(json.loads(self.kv.values[b.key])['body'])['hot']
        self.assertEqual(hot[self.sid]['0']['_amend'][1],{'value':8,'_append':[None]})
        b=self.load()
        b.publish(self.kv,month='2026-12')
        self.assertEqual(self.load().rows,b.rows)

    def test_seal_month_once_and_keep_recent_out_of_cold_page(self):
        b=self.load()
        b.rows[self.sid]['6']={'value':6}
        b.publish(self.kv,month='2026-11')
        b=self.load()
        self.assertEqual(b.publish(self.kv,month='2026-12')['pages'],1)
        b=self.load()
        self.assertEqual(set(b.hot[self.sid]),{'5','6'})
        self.assertEqual(set(b.cold[self.sid]),set('01234'))
        self.assertEqual(b.publish(self.kv,month='2026-12')['writtenBytes'],0)

    def test_frozen_keys_and_missing_switch(self):
        for key in ('macro:core:v1:release:x','estate:core:v1:year:x','valuation:history:v1:x','dashboard:funding:v1'):
            with self.assertRaises(ValueError):
                CloudflareKVClient.check_writable(key)
        self.kv.values.pop(SWITCH)
        with self.assertRaises(RuntimeError):
            self.load()

    def test_corrupt_and_stale_writers_refused(self):
        b=self.load()
        other=self.load()
        other.rows[self.sid]['5']={'value':8}
        other.publish(self.kv,month='2026-11')
        with self.assertRaises(RuntimeError):
            b.publish(self.kv,month='2026-11')
        self.kv.values[next(iter(b.pages))]='{}'
        with self.assertRaises(ValueError):
            self.load()

    def test_aliases_and_conflicts(self):
        b=self.load()
        alias=CORE+'marketreview.bond_10y'
        b.rows[alias]['2']={'value':2,'quality':'secondary'}
        link(b)
        self.assertNotIn('value',b.rows[alias]['2'])
        self.assertEqual(resolve(b,'2',b.rows[alias]['2'])['value'],2)
        b.rows[alias]['3']={'value':0}
        with self.assertRaises(ValueError):
            link(b)

    def test_missing_date_is_not_a_correction(self):
        b=self.load()
        incoming=Book('market')
        incoming.rows[self.sid]['4']={'value':4}
        with self.assertRaises(ValueError):
            reconcile(b,incoming)
        self.assertEqual(self.kv.writes,[])

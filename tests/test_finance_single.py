import json
import unittest
from core.finance_book import Book, PREFIX, SWITCH, FORMAT, decode
from core.finance_codec import CORE, FUND, link, resolve
from core.finance_runtime import reconcile, refresh_aliases, same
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

    def test_repo_daily_confirmation_wins_over_replayed_quotes_even_at_same_value(self):
        from core.macro_core_kv import MacroKVArchive
        from core.market_observation_sources import parse_repo, parse_repo_history
        kv = MemoryKV()
        kv.finance_remote = True
        kv.values[SWITCH] = packed({'format': FORMAT})
        book = Book('market')
        book.meta['core'] = dict(version=1, storage='kv', series={}, documents={}, sources={})
        book.meta['funding'] = dict(version=1, series={}, generatedAt='2026-12-01')
        book.publish(kv, bootstrap=True)
        def quote(time, value):
            return parse_repo({'data': {'showDateCN': '2026-12-03 ' + time}, 'records': [
                dict(date='26-12-03', productCode=code, weightedRate=str(value))
                for code in ('DR001', 'DR007')]}, 'https://www.chinamoney.com.cn/prr-md.json')
        def daily(value):
            return parse_repo_history(f'2026-12-03,,,,,,{value},{value},1.3\n',
                                      'https://www.chinamoney.com.cn/prr-chrt.csv')
        def run(day, *releases):
            kv.writes.clear()
            archive = MacroKVArchive(kv, f'2026-12-0{day}T12:00:00+00:00')
            for release in releases:
                archive.ingest(release)
            archive.source_status('reporates')
            archive.publish()
            saved = Book.load(kv, 'market')
            return [saved.rows[CORE+'reporates.'+metric]['2026-12-03'] for metric in ('dr001', 'dr007')]
        for point in run(3, quote('12:30', 1.2), quote('10:30', 1.1)):
            self.assertEqual(point['observationStatus'], 'intraday')
            self.assertEqual(point['value'], 1.2)
        for point in run(4, daily(1.2), quote('16:00', 1.3)):
            self.assertNotIn('observationStatus', point)
            self.assertTrue(point['sourceUrl'].endswith('prr-chrt.csv'))
            self.assertIn('日度加权利率', point['sourceName'])
            self.assertFalse(point.get('revisions'))
        for point in run(5, daily(1.4), quote('16:00', 1.3)):
            self.assertEqual(point['value'], 1.4)
            self.assertEqual([r['value'] for r in point['revisions']], [1.2])
        run(6, daily(1.4), quote('16:00', 1.3))
        self.assertEqual(kv.writes, [])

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

    def test_unchanged_resolved_alias_follows_revision_regardless_of_import_order(self):
        owner, alias = CORE+'margin.sh_close', CORE+'marketpe.sh_close'
        day = '2026-12-14'
        for order in [(owner,alias), (alias,owner)]:
            book = Book('market')
            book.rows[owner][day] = {'value':100}
            book.rows[alias][day] = {'ref':[owner,None]}
            updated = Book('market')
            for sid in order:
                updated.rows[sid][day] = ({'value':110,'revisions':[{'value':100}]}
                                          if sid == owner else {'value':100})
            reconcile(book,updated)
            refresh_aliases(book)
            self.assertEqual(book.rows[alias][day], {'ref':[owner,None]})
            self.assertEqual(resolve(book,day,book.rows[alias][day])['value'],110)
            self.assertEqual(book.rows[owner][day]['revisions'],[{'value':100}])
            updated.rows[alias][day] = {'value':120}
            with self.assertRaisesRegex(ValueError,'Conflicting'):
                refresh_aliases(book)

    def test_equivalent_attribution_does_not_hide_distinct_documents_or_revisions(self):
        base = dict(value=40, quality='official', schema='nbs-house-price-tables-v2',
                    sourceUrl='https://www.stats.gov.cn/sj/zxfbhjd/202611/t20261116_1965836.html')
        current = dict(base, sourceUrl=base['sourceUrl'].replace('zxfbhjd','zxfb'))
        self.assertTrue(same(base, current))
        self.assertFalse(same(dict(base,sourceName='A'), dict(current,sourceName='B')))
        for field,value in [('quality','secondary'),('schema','v3'),('value',41),
                ('sourceUrl',current['sourceUrl'].replace('1965836','1965837')),
                ('observationStatus','daily'),('publishedDate','2026-12-14')]:
            self.assertFalse(same(base,dict(current,**{field:value})))

    def test_source_label_only_changes_create_no_evidence_or_storage(self):
        from core.macro_core_kv import MacroKVArchive
        kv=MemoryKV()
        kv.finance_remote=True
        kv.values[SWITCH]=packed({'format':FORMAT})
        book=Book('market')
        book.meta['core']=dict(version=1,storage='kv',series={},documents={},sources={})
        book.meta['funding']=dict(version=1,series={},generatedAt='2026-12-01')
        book.publish(kv,bootstrap=True)
        for n,value in enumerate((12,12,14)):
            kv.writes.clear()
            archive=MacroKVArchive(kv,f'2026-12-0{n+1}T10:00:00+00:00')
            row=dict(metric='weekly',label='weekly',frequency='weekly',date='2026-11-30',
                     value=value,unit='CNY',quality='industry')
            if not n:
                row['sourceName']='original'
            archive.ingest(dict(group='pig',schema='hog-weekly-history-v1',source='hog',
                                url='https://example.org/weekly',records=[row]))
            archive.publish()
            self.assertEqual(kv.writes,[] if n==1 else [book.key])
        point=Book.load(kv,'market').rows[CORE+'pig.weekly']['2026-11-30']
        self.assertEqual(point['revisions'][0]['sourceName'],'original')

    def test_corrected_close_only_advances_a_proven_alias_reference(self):
        owner, alias = CORE+'margin.sh_close', CORE+'marketpe.sh_close'
        book = Book('market')
        evidence = dict(sourceUrl='https://example.org/day', quality='secondary',
                        releaseKey='evidence:sha256:old', collectedAt='12:00')
        for day in ('2026-12-11','2026-12-14'):
            book.rows[owner][day] = dict(evidence,value=101,collectedAt='16:00',
                releaseKey='evidence:sha256:new',revisions=[dict(evidence,value=100)])
            book.rows[alias][day] = dict(evidence,ref=[owner,None])
        book.rows[alias]['2026-12-11']['releaseKey']='other'
        refresh_aliases(book)
        self.assertEqual(book.rows[alias]['2026-12-11']['releaseKey'],'other')
        self.assertEqual(book.rows[alias]['2026-12-14'],dict(evidence,ref=[owner,None],
                         collectedAt='16:00',releaseKey='evidence:sha256:new'))

    def test_nbs_url_alias_does_not_mask_a_real_reversion(self):
        from core.estate_core_sources import EstateKVArchive
        kv=MemoryKV()
        kv.finance_remote=True
        kv.values[SWITCH]=packed({'format':FORMAT})
        book=Book('estate')
        book.meta['core']=dict(version=1,storage='kv',series={},documents={},sources={})
        book.publish(kv,bootstrap=True)
        for n,(path,value) in enumerate([('zxfbhjd',100),('zxfb',100),('zxfb',99),
                                          ('zxfbhjd',100),('zxfb',100)]):
            kv.writes.clear()
            archive=EstateKVArchive(kv,f'2026-12-0{n+1}T10:00:00+00:00')
            row=dict(metric='price',label='price',frequency='monthly',date='2026-10-31',
                     value=value,unit='index',quality='official')
            archive.ingest(dict(group='estate_chengdu_price',schema='nbs-house-price-tables-v2',
                source='NBS',url=f'https://www.stats.gov.cn/sj/{path}/202611/t20261116_1965836.html',
                records=[row]))
            archive.publish()
            self.assertEqual(kv.writes,[] if n in (1,4) else [book.key])
        point=Book.load(kv,'estate').rows['estate.kvcore.estate_chengdu_price.price']['2026-10-31']
        self.assertEqual([r['value'] for r in point['revisions']]+[point['value']],[100,99,100])

import copy
import unittest
from core.chengdu_land import (grid, parcel_code, classify_use, area, price, notice_id,
    parse_result, aggregate, monthly_release, encode_ledger, decode_ledger)
from bs4 import BeautifulSoup


def doc(title, table, links=''):
    return f'<h2 class="detail-title">{title}</h2><span class="title-date">日期：2026-12-09</span>{links}<table>{table}</table>'


def row(*cells): return '<tr>' + ''.join('<td>' + str(c) + '</td>' for c in cells) + '</tr>'


class LandTests(unittest.TestCase):
    def test_official_ids_use_and_units(self):
        self.assertEqual(notice_id('LandNoticeContent.aspx?id=ABCD'), 'ABCD')
        self.assertEqual(parcel_code(' SLG-（07）-2026-017 '), 'SLG-(07)-2026-017')
        self.assertEqual(parcel_code('510129009002GB08003(BZD)'), '510129009002GB08003(BZD)')
        self.assertEqual(classify_use('二类城镇住宅用地70年'), 'residential')
        self.assertEqual(classify_use('住宅兼容商业'), 'mixed')
        self.assertEqual(classify_use('商业用地40年'), 'other')
        self.assertEqual(classify_use(''), 'unknown')
        self.assertEqual(area('6751.98平方米，合10.1280亩'), 6751.98)
        self.assertAlmostEqual(area('3亩'), 2000)
        self.assertEqual(price('11000元/平方米', original_start='楼面地价：10000元/平方米'), ['floor', 11000])
        self.assertEqual(price('380万元/亩'), ['mu', 380])
        self.assertEqual(price('100万元'), ['total_wan', 100])
        with self.assertRaises(ValueError): price('--')
        with self.assertRaises(ValueError): area('未知')

    def test_rowspan_expansion_keeps_real_columns(self):
        table = BeautifulSoup('<table><tr><td rowspan="2">A</td><td colspan="2">B</td></tr><tr><td>C</td><td>D</td></tr></table>', 'html.parser').table
        self.assertEqual(grid(table), [['A', 'B', 'B'], ['A', 'C', 'D']])

    def test_company_name_cannot_determine_residential_use(self):
        link = '<div onclick="location.href=\'/sitenew/notice/LandTrade/LandNoticeContent.aspx?id=123\'">拍卖公告</div>'
        result = doc('拍卖会成交结果一览表(2026年12月09日)', row('序号','宗地编号','净用地面积','成交价','竞得人') + row(1,'CD2026-01','1000平方米','380万元/亩','某住宅房地产公司'), link)
        original = doc('拍卖出让公告', row('序号','宗地编号','净用地面积（平方米）','土地用途及使用年限','拍卖起叫价') + row(1,'CD2026-01','1000','商业用地40年','380万元/亩'))
        parsed = parse_result(result, 'RESULT', '市本级', lambda _: original)
        self.assertEqual(parsed['rows'][0]['status'], 'excluded')
        self.assertEqual(parsed['rows'][0]['kind'], 'other')
        wrong = original.replace('CD2026-01','CD2026-02').replace('商业用地40年','住宅用地70年')
        self.assertEqual(parse_result(result, 'RESULT', '市本级', lambda _: wrong)['rows'][0]['status'], 'unresolved')

    def test_transaction_date_not_publication_date(self):
        result = doc('挂牌会结果一览表(2026年11月27日到2026年12月09日)', row('序号','宗地编号','净用地面积','土地用途','成交价','竞得人') + row(1,'CD2026-01','1000平方米','住宅用地','380万元/亩','A'))
        self.assertEqual(parse_result(result, 'R','市本级',lambda _: '')['rows'][0]['status'], 'unresolved')

    def test_dedup_failure_and_later_correction(self):
        p = {'code':'CD2026-01','origin':'123','notice':'A','published':'2026-12-09','rank':1,
            'status':'sold','kind':'residential','date':'2026-12-09','area':10000,'price':['floor',10000]}
        notices = {'A':{'published':'2026-12-09','rows':[p]}, 'B':{'published':'2026-12-09','rows':[dict(p,origin='456',notice='B')]}}
        months, audit = aggregate(notices)
        self.assertEqual(len(months['2026-12']['residential']),1)
        release = monthly_release('2026-12',months['2026-12'],'hash')
        self.assertEqual(next(r['value'] for r in release['records'] if r['metric']=='residential_count'),1)
        self.assertEqual(next(r['value'] for r in release['records'] if r['metric']=='residential_area'),1)
        corrected = {'A':notices['A'], 'C':{'published':'2026-12-10','rows':[dict(p,notice='C',published='2026-12-10',rank=2,status='failed')]}}
        self.assertEqual(aggregate(corrected)[0], {})
        conflict = copy.deepcopy(notices)
        conflict['B']['rows'][0]['area']=20000
        self.assertEqual(aggregate(conflict)[0], {})
        self.assertEqual(aggregate(conflict)[1]['blockedMonths'], ['2026-12'])
        notices['bad']={'published':'2026-12-01','rows':[],'error':'missing source'}
        self.assertEqual(aggregate(notices)[0], {})

    def test_compact_evidence_roundtrip_and_no_duplicate_month_writes(self):
        from scripts.collect_chengdu_land import LandArchive
        from core.macro_core_kv import MemoryKV
        ledger={'schema':'chengdu-land-parcels-v1','year':'2026','notices':{}}
        self.assertEqual(decode_ledger(encode_ledger(ledger)),ledger)
        kv=MemoryKV();a=LandArchive(kv);a.stage_ledger('2026',ledger);a.publish()
        a=LandArchive(kv);a.stage_ledger('2026',ledger)
        self.assertEqual(a.land_pending,{})
        self.assertEqual(a.pending,{})
        with self.assertRaises(Exception): decode_ledger(encode_ledger(ledger).replace('gzip-base64','other'))


if __name__ == '__main__': unittest.main()

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.long_market_history import parse_shibor, parse_bonds, parse_sugar, parse_forex_frame, LongMarketHistoryClient


class NativeHistoryTests(unittest.TestCase):
    def test_shibor_never_forward_fills_a_missing_tenor(self):
        rows = [{'REPORT_DATE': '2006-10-08', 'IR_RATE': '1.5'}, {'REPORT_DATE': '2006-10-09', 'IR_RATE': None}]
        records = parse_shibor(rows, 'm3', '三个月')
        self.assertEqual([(r['date'], r['value']) for r in records], [('2006-10-08', 1.5)])
        self.assertEqual(records[0]['quality'], 'secondary')

    def test_bond_spreads_use_same_day_observations_and_explicit_units(self):
        values = [{'SOLAR_DATE': '2002-01-04', 'EMM00166466': 3, 'EMM00588704': 2, 'EMG00001310': 5},
                  {'SOLAR_DATE': '2002-01-05', 'EMM00166466': None, 'EMM00588704': 2, 'EMG00001310': 5}]
        bond = parse_bonds(values, 'bond'); cross = parse_bonds(values, 'crossborder')
        self.assertEqual([(r['value'], r['unit']) for r in bond if r['metric'] == 'spread'], [(100, 'bp')])
        self.assertEqual([(r['value'], r['unit']) for r in cross if r['metric'] == 'spread'], [(2, '百分点')])
        self.assertTrue(all(r['date'] == '2002-01-04' for r in bond if r['metric'] == 'spread'))

    def test_sugar_uses_named_fields_not_dictionary_order_or_hardcoded_repairs(self):
        records = parse_sugar({'category': ['2005-10-03', '2005-10-04'], 'data': {
            '现货价格': ['4000', '0'], '原糖价格': ['17.8', '17.9'], '综合价格': ['3927', '--']}})
        self.assertEqual([(r['metric'], r['value']) for r in records], [('price', 3927), ('spot_price', 4000)])
        with self.assertRaises(ValueError): parse_sugar({'category': ['2005-10-03'], 'data': {}})

    def test_forex_preserves_cny_per_100_jpy_and_converts_other_100_currency_quotes(self):
        import pandas as pd
        records = parse_forex_frame(pd.DataFrame([{'日期': '1994-01-01', '美元': 870, '欧元': None, '日元': 8.2, '英镑': 1300}]))
        self.assertEqual({r['metric']: r['value'] for r in records}, {'usd': 8.7, 'gbp': 13, 'jpy': 8.2})
        self.assertTrue(all(r['date'] == '1994-01-01' for r in records))

    def test_forex_workbook_continuation_uses_installed_html_parser_and_keeps_source_urls(self):
        import pandas as pd
        client = LongMarketHistoryClient()
        workbook = 'https://www.safe.gov.cn/test.xlsx'
        query = 'https://www.safe.gov.cn/AppStructured/hlw/RMBQuery.do'
        response = SimpleNamespace(url=query, text='<table><tr><th>日期</th><th>美元</th><th>欧元</th><th>日元</th><th>英镑</th></tr>'
                                   '<tr><td>2026-12-04</td><td>700</td><td>--</td><td>--</td><td>--</td></tr></table>',
                                   content=b'TEST ONLY', raise_for_status=lambda: None)
        with patch.object(client, 'get', side_effect=lambda url, binary=False: b'TEST ONLY' if binary else
                          '<a href="/test.xlsx">人民币汇率中间价</a>'), \
             patch.object(client.session, 'post', return_value=response), \
             patch('pandas.read_excel', return_value=pd.DataFrame([{'日期': '1994-01-01', '美元': 870, '欧元': None, '日元': None, '英镑': None}])):
            result = next(client.collect('forex'))
        self.assertEqual([(r['date'], r['value']) for r in result['records']], [('1994-01-01', 8.7), ('2026-12-04', 7)])
        self.assertEqual([r['sourceUrl'] for r in result['records']], [workbook, query])

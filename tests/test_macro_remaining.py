import unittest

from core.macro_core_kv import MacroKVArchive, MemoryKV
from scripts.repair_macro_remaining import repair, OMO_SEED, OMO_DATE, OMO_METRICS, FX_STARTS


class Native:
    def collect(self, group):
        assert group == 'forex'
        yield {'group': 'forex', 'source': 'test fixture', 'url': 'https://www.safe.gov.cn/test',
               'schema': 'native-market-history-v1', 'text': 'TEST ONLY', 'publishedAt': None, 'publishedDate': None,
               'records': [{'metric': m, 'label': m, 'date': d, 'value': 1.0, 'unit': 'test', 'frequency': 'daily'}
                           for m, d in FX_STARTS.items()]}


class Official:
    def get(self, url):
        assert url == OMO_SEED
        return ('<title>TEST ONLY</title><div id="zoom">2023年1月12日逆回购操作'
                '<table><tr><td>7天</td><td>650亿元</td><td>2.00%</td></tr>'
                '<tr><td>14天</td><td>520亿元</td><td>2.15%</td></tr></table></div>')


class RemainingRepairTests(unittest.TestCase):
    def test_targeted_repair_is_idempotent_and_keeps_original_frequency(self):
        kv = MemoryKV(); first = MacroKVArchive(kv)
        self.assertEqual(repair(first, Official(), Native()), ['forex', 'policyfunds:2023-01-12'])
        first.publish()
        self.assertTrue(all(r['frequency'] == 'daily' for r in first.manifest['series']))
        points = first.shard('policyfunds', '2023')['series']
        self.assertEqual({m: points['finance.kvcore.policyfunds.' + m]['points'][OMO_DATE]['value'] for m in OMO_METRICS},
                         {'repo_7d_amount': 650, 'repo_7d_rate': 2, 'repo_14d_amount': 520, 'repo_14d_rate': 2.15})
        second = MacroKVArchive(kv)
        self.assertEqual(repair(second, object(), object()), [])

    def test_date_is_verified_in_shard_not_assumed_from_catalog_or_document(self):
        kv = MemoryKV(); first = MacroKVArchive(kv); repair(first, Official(), Native()); first.publish()
        second = MacroKVArchive(kv)
        del second.shard('policyfunds', '2023')['series']['finance.kvcore.policyfunds.repo_14d_rate']['points'][OMO_DATE]
        self.assertEqual(repair(second, Official(), object()), ['policyfunds:2023-01-12'])
        self.assertIn(OMO_DATE, second.shard('policyfunds', '2023')['series']['finance.kvcore.policyfunds.repo_14d_rate']['points'])

    def test_changed_official_template_fails_without_estimates(self):
        class Changed(Official):
            def get(self, url): return super().get(url).replace('2023年1月12日', '2023年1月13日')
        with self.assertRaisesRegex(ValueError, 'contract changed'):
            repair(MacroKVArchive(MemoryKV()), Changed(), Native())

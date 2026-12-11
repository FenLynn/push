import copy
import unittest
from core.estate_core_sources import EstateKVArchive
from core.macro_core_kv import MemoryKV
from scripts.verify_estate_prices import verify_prices


class PriceAcceptanceTests(unittest.TestCase):
    def test_exact_history_readback_is_readonly_and_missing_points_fail(self):
        kv = MemoryKV()
        a = EstateKVArchive(kv)
        a.ingest({'group': 'estate_chengdu_price', 'url': 'https://www.stats.gov.cn/a.html', 'title': 'official',
            'text': 'verified table', 'schema': 'nbs-house-price-tables-v2', 'source': 'NBS',
            'records': [{'metric': 'second_hand_yoy', 'label': '二手房同比指数', 'date': '2011-01-31', 'value': 102.1,
                         'unit': '指数', 'frequency': 'monthly', 'quality': 'official'}]})
        a.publish()
        bundle = {'report': {'sources': {'prices': {'status': 'ok'}}}, 'shards': copy.deepcopy(a.shards)}
        before = copy.deepcopy(kv.values)
        coverage = verify_prices(kv, bundle, waits=())
        self.assertEqual(coverage[0]['first'], '2011-01-31')
        self.assertEqual(kv.values, before)
        bundle['shards']['estate_chengdu_price:2011']['series']['estate.kvcore.estate_chengdu_price.second_hand_yoy']['points']['2011-01-31']['value'] = 0
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            verify_prices(kv, bundle, waits=())


if __name__ == '__main__': unittest.main()

import copy
import json
import unittest
from core.estate_core_sources import EstateKVArchive
from core.macro_core_kv import MemoryKV
from scripts.verify_estate_prices import verify_prices


class PriceAcceptanceTests(unittest.TestCase):
    def test_batch_preflight_preserves_normal_ingestion_and_fails_closed(self):
        class BulkKV(MemoryKV):
            def __init__(self):
                super().__init__()
                self.bulk_calls, self.release_reads, self.omit = 0, 0, False
            def get(self, key):
                if ':release:' in key: self.release_reads += 1
                return super().get(key)
            def get_many(self, keys):
                self.bulk_calls += 1
                return {'success': True, 'values': {} if self.omit else {key: self.values.get(key) for key in keys}}
        releases = [{'group': 'estate_chengdu_price', 'url': f'https://www.stats.gov.cn/{i}.html',
            'title': 'official', 'text': 'verified', 'schema': 'nbs-house-price-tables-v2', 'source': 'NBS',
            'records': [{'metric': 'new_home_yoy', 'label': 'index', 'date': f'2011-{i:02d}-01',
                'value': 100+i, 'unit': 'index', 'frequency': 'monthly'}]} for i in range(1, 13)]
        kv = BulkKV()
        a = EstateKVArchive(kv, now='2026-12-12T00:00:00Z')
        a.ingest_price_batch(releases)
        self.assertEqual(kv.bulk_calls, 1)
        self.assertEqual(kv.release_reads, 0)
        plain = EstateKVArchive(MemoryKV(), now=a.now)
        for release in releases: plain.ingest(release)
        self.assertEqual(a.shards, plain.shards)
        self.assertEqual(a.pending, plain.pending)
        # A staged release from an interrupted publication keeps its evidence.
        key, staged = next(iter(a.pending.items()))
        kv.values[key] = json.dumps(staged)
        retry = EstateKVArchive(kv, now='2026-12-12T01:00:00Z')
        retry.ingest_price_batch(releases)
        self.assertNotIn(key, retry.pending)
        self.assertEqual(retry.manifest['documents'][key.split(':')[4]]['firstSeenAt'], staged['firstSeenAt'])
        kv.omit = True
        broken = EstateKVArchive(kv)
        with self.assertRaisesRegex(RuntimeError, 'Incomplete'):
            broken.ingest_price_batch(releases)
        self.assertEqual(broken.pending, {})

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

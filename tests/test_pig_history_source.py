import datetime as dt
import unittest

from core.pig_history_source import parse_pig_history
from core.macro_core_kv import MacroKVArchive, MemoryKV


def cells(day, index=92.88, price=13.49):
    stamp = dt.datetime.fromisoformat(day).replace(tzinfo=dt.timezone(dt.timedelta(hours=8)))
    return [int(stamp.timestamp() * 1000), index, None, None, None, 0.0, price, 0]


class HogHistoryTests(unittest.TestCase):
    def test_original_dates_prices_weekly_frequency_and_units_survive_kv(self):
        release = parse_pig_history({'data': [cells('2015-01-05'), cells('2026-11-30', 68.93, 10.01)]})
        kv = MemoryKV(); archive = MacroKVArchive(kv)
        archive.ingest(release); archive.publish()
        self.assertEqual(len(archive.manifest['series']), 2)
        price = next(r for r in archive.manifest['series'] if r['metric'] == 'transaction_price')
        self.assertEqual(price['frequency'], 'weekly')
        self.assertEqual(price['unit'], '元/公斤')
        self.assertEqual(price['firstDate'], '2015-01-05')
        self.assertEqual(price['count'], 2, 'Missing weeks are not invented')
        self.assertEqual(price['latest']['value'], 10.01)
        self.assertIsNone(price['latest']['publishedAt'])
        self.assertTrue(all(k == 'dashboard:macro-core:v1' or k.startswith('macro:core:v1:') for k in kv.writes))

    def test_missing_value_is_absent_not_zero_and_invalid_schema_fails(self):
        release = parse_pig_history({'data': [cells('2015-01-05', price=None)]})
        self.assertEqual([r['metric'] for r in release['records']], ['index'])
        self.assertEqual(len(parse_pig_history({'data': [cells('2015-01-05')] * 2})['records']), 2)
        for data in [{'data': []}, {'data': [[1, 2]]}, {'data': [cells('2015-01-05', price=-1)]},
                     {'data': [cells('2015-01-05'), cells('2015-01-05', price=14)]}, {'data': [cells('2015-01-05', price=True)]}]:
            with self.assertRaises(ValueError): parse_pig_history(data)

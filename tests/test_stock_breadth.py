import datetime as dt
import json
import unittest
from unittest.mock import Mock, patch

from scripts import collect_stock_breadth as breadth


DAY = dt.date(2026, 12, 31)
NOW = dt.datetime(2026, 12, 31, 17, tzinfo=breadth.CST)


def quote(close='10.00', previous='10.00', hi='11', lo='9', volume='10', time='20261231153000'):
    q = [''] * 49
    q[2], q[3], q[4], q[6], q[30], q[47], q[48] = '600000', close, previous, volume, time, hi, lo
    return q


def sample():
    return {'date': DAY.isoformat(), 'sampleSize': 5579, 'upCount': 4758, 'downCount': 711,
            'medianChange': 1.6129, 'avgChange': 2.0209, 'limitSampleSize': 5576,
            'limitUp': 81, 'limitDown': 30}


class StockBreadth(unittest.TestCase):
    def test_valid_quotes_only_and_limits_are_real_prices(self):
        data = [quote(close='11'), quote(close='9'), quote(close='11', hi='12', lo='8'),
                quote(close='12', hi='-1', lo='-1'), quote(), quote(volume='0', time='')]
        with patch.object(breadth, 'MIN_SAMPLE', 5):
            row = breadth.aggregate(DAY, data)
        self.assertEqual((row['sampleSize'], row['limitSampleSize']), (5, 4))
        self.assertEqual((row['upCount'], row['downCount']), (3, 1))
        self.assertEqual((row['limitUp'], row['limitDown']), (1, 1))
        self.assertEqual((row['medianChange'], row['avgChange']), (10, 6))

    def test_mixed_or_intraday_samples_not_published(self):
        for stamp in ['20261230163000', '20261231145959', '']:
            with self.assertRaises(ValueError):
                breadth.aggregate(DAY, [quote(time=stamp)])
        with self.assertRaises(ValueError):
            breadth.aggregate(DAY, [quote()])

    def test_universe_terminal_page_and_count_check(self):
        session = Mock()
        session.get.return_value.json.side_effect = [3, [{'symbol': n} for n in
            ('sh600000', 'sz000001', 'bj920000')], None, 4]
        with patch.object(breadth, 'MIN_SAMPLE', 3), self.assertRaisesRegex(ValueError, 'unstable'):
            breadth.universe(session)

    def test_missing_quote_rejected(self):
        session = Mock()
        session.get.return_value.content = ('v_sh600000="' + '~'.join(quote()) + '";').encode()
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            list(breadth.quote_rows(session, ['sh600000', 'sz000001']))

    def test_index_quote_must_match_bar(self):
        session = Mock()
        q = quote()
        q[2] = '000001'
        session.get.return_value.json.return_value = {'data': {'sh000001': {
            'day': [['2026-12-31', '9', '10', '11', '9', '1000']], 'qt': {'sh000001': q}}}}
        self.assertEqual(breadth.closed_date(session, 'sh000001'), DAY)
        q[3] = '10.01'
        with self.assertRaises(ValueError):
            breadth.closed_date(session, 'sh000001')

    @patch.object(breadth, 'closed_date')
    def test_holiday_and_mismatched_market_dates(self, closed):
        closed.return_value = DAY
        self.assertIsNone(breadth.collect(Mock(), NOW.replace(hour=15)))
        self.assertIsNone(breadth.collect(Mock(), NOW + dt.timedelta(days=2)))
        closed.assert_not_called()
        self.assertIsNone(breadth.collect(Mock(), NOW + dt.timedelta(days=1)))
        closed.side_effect = [DAY, DAY - dt.timedelta(days=1)]
        with self.assertRaises(ValueError):
            breadth.collect(Mock(), NOW)

    @patch.object(breadth, 'require_enabled')
    @patch.object(breadth, 'put_checked')
    @patch.object(breadth, 'read')
    def test_publish_once_and_preserve_revision_deltas(self, read, put, _):
        kv = Mock()
        read.return_value = None
        self.assertEqual(breadth.publish(kv, sample(), NOW), 'updated')
        self.assertEqual(put.call_args.args[1], 'finance:single:v2:stock-breadth')
        read.return_value = put.call_args.args[2]
        self.assertEqual(breadth.publish(kv, sample(), NOW), 'unchanged')
        put.assert_called_once()
        self.assertEqual(breadth.publish(kv, dict(sample(), upCount=4757), NOW), 'updated')
        rows = json.loads(put.call_args.args[2])['rows']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['revisions'][0]['previous'], {'upCount': 4758})
        self.assertEqual(rows[0]['upCount'], 4757)

    @patch.object(breadth, 'require_enabled')
    @patch.object(breadth, 'put_checked')
    @patch.object(breadth, 'read')
    def test_conflict_or_incompatible_old_data_never_overwritten(self, read, put, _):
        read.return_value = '{"source":"sina","schema":1,"rows":[]}'
        with self.assertRaises(ValueError):
            breadth.publish(Mock(), sample(), NOW)
        read.side_effect = [None, 'changed']
        with self.assertRaises(RuntimeError):
            breadth.publish(Mock(), sample(), NOW)
        with self.assertRaises(ValueError):
            breadth.publish(Mock(), sample(), NOW + dt.timedelta(days=1))
        put.assert_not_called()

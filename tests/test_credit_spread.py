import datetime as dt
import json
import unittest
from unittest.mock import Mock, patch

from core.finance_book import FORMAT, SWITCH
from core.macro_core_kv import MemoryKV
from scripts import collect_credit_spread as spread

NOW = dt.datetime(2026, 12, 31, 20, tzinfo=spread.CST)
DAY = '2026-12-31'
PREV = '2026-12-30'
BANK = '中债商业银行普通债收益率曲线(AAA)'
LATEST = {'date': DAY, 'value': 42.21}


def table(history=False, day=DAY, notes='1.5901', govt='1.1680'):
    header = ['曲线名称', '日期'] if history else [day + '(%)']
    # Deliberately place 3Y between a short and long tenor. The bank AAA
    # yield is neither the target nor a substitute for a missing note yield.
    rows = [header + ['3月', '3<!-- 年 -->年', '30年']]
    for name, value in [(BANK, '1.4714'), (spread.GOVT, govt), (spread.NOTES, notes)]:
        rows.append([name] + ([day] if history else []) + ['1.2000', value, ''])
    content = ''.join('<tr><td>' + '</td><td>'.join(r) + '</td></tr>' for r in rows)
    return '<div id="gjqxData"><table>' + content + '</table></div>'


class CreditSpread(unittest.TestCase):
    def setUp(self):
        self.kv = MemoryKV()
        self.kv.values[SWITCH] = json.dumps({'format': FORMAT})

    def test_public_pair_as_bp_with_daily_cross_check(self):
        session = Mock()
        session.get.side_effect = [Mock(content=table().encode()), Mock(content=table(True).encode())]
        self.assertEqual(spread.collect(session, NOW), [LATEST])
        self.assertEqual(session.get.call_args.kwargs['params'], {
            'startDate': '2026-01-01', 'endDate': DAY, 'gjqx': 3, 'qxId': 'ycqx', 'locale': 'cn_ZH'})

    def test_no_daily_request_before_beijing_1800(self):
        session = Mock()
        self.assertEqual(spread.collect(session, NOW.replace(hour=17, minute=59)), [])
        self.assertEqual(spread.collect(session, NOW.replace(hour=9, tzinfo=dt.timezone.utc)), [])
        session.get.assert_not_called()
        with self.assertRaises(ValueError):
            spread.publish(self.kv, [LATEST], NOW.replace(hour=17))
        self.assertEqual(self.kv.writes, [])

    def test_missing_wrong_duplicate_and_misaligned_curves_are_not_data(self):
        bad = [table().replace(spread.NOTES, BANK), table().replace(BANK, spread.NOTES),
               table().replace('3月', '3年'), table().replace('3<!-- 年 -->年', '5年'),
               table().replace('(%)', '(BP)'), table().replace('1.5901', 'NaN'),
               table().replace('1.5901', '—'), table().replace('<td>1.1680</td>', ''),
               table(day='2026-02-29'), '<input id="gzr" value="2026-12-30">' + table()]
        for html in bad:
            with self.subTest(html=html), self.assertRaises(ValueError):
                spread.curves(html)
        with self.assertRaises(ValueError):
            spread.curves(table(True).replace(DAY, PREV, 2), history=True)

    @patch.object(spread, 'get')
    def test_holiday_does_not_relabel_prior_date_or_discard_negative_or_zero_spreads(self, get):
        holiday = NOW + dt.timedelta(days=1)
        for notes, value in [('1.1680', 0), ('1.1679', -0.01)]:
            get.side_effect = [table(notes=notes), table(True, notes=notes)]
            self.assertEqual(spread.collect(Mock(), holiday), [{'date': DAY, 'value': value}])

    @patch.object(spread, 'get')
    def test_wrong_date_or_disagreement_even_when_spread_matches(self, get):
        for history in [table(True, day=PREV), table(True, notes='1.5902', govt='1.1681')]:
            get.side_effect = [table(), history]
            with self.assertRaises(ValueError):
                spread.collect(Mock(), NOW)
        get.side_effect = [table()]
        with self.assertRaises(ValueError):
            spread.collect(Mock(), NOW - dt.timedelta(days=1))

    def test_single_write_idempotency_backfill_and_revision_reversal(self):
        self.assertEqual(spread.KEY, 'finance:single:v2:credit-spread')
        self.assertEqual(spread.publish(self.kv, [LATEST], NOW), 'updated')
        self.assertEqual(spread.publish(self.kv, [LATEST], NOW), 'unchanged')
        self.assertEqual(self.kv.writes, [spread.KEY])
        initial = {'date': PREV, 'value': 39.2}
        self.assertEqual(spread.publish(self.kv, [initial, LATEST], NOW), 'updated')
        self.assertEqual(spread.publish(self.kv, [dict(initial, value=40), LATEST], NOW), 'updated')
        self.assertEqual(spread.publish(self.kv, [initial, LATEST], NOW), 'updated')
        self.assertEqual(spread.publish(self.kv, [LATEST], NOW), 'unchanged')
        self.assertEqual(json.loads(self.kv.values[spread.KEY]), {
            'schema': 1, 'source': 'chinabond', 'rows': [dict(initial, revisions=[39.2, 40]), LATEST]})
        self.assertEqual(self.kv.writes, [spread.KEY] * 4)

    def test_invalid_rows_archive_and_conflict_fail_closed(self):
        for rows in [[LATEST, LATEST], [dict(LATEST, value=False)], [dict(LATEST, value=float('inf'))],
                     [dict(LATEST, date='2027-01-01')], [dict(LATEST, other=1)]]:
            with self.assertRaises(ValueError):
                spread.publish(self.kv, rows, NOW)
        self.kv.values[spread.KEY] = '{"schema":1,"source":"other","rows":[]}'
        with self.assertRaises(ValueError):
            spread.publish(self.kv, [LATEST], NOW)
        self.kv.values[spread.KEY] = json.dumps({'schema': 1, 'source': 'chinabond',
                                               'rows': [dict(LATEST, revisions=[None])]})
        with self.assertRaises(ValueError):
            spread.publish(self.kv, [LATEST], NOW)
        with patch.object(spread, 'read', side_effect=[None, 'changed']), self.assertRaises(RuntimeError):
            spread.publish(self.kv, [LATEST], NOW)
        self.assertEqual(self.kv.writes, [])

    def test_dry_run_does_not_publish(self):
        with patch.object(spread.sys, 'argv', ['collect_credit_spread.py', '--dry-run']), \
                patch.object(spread, 'collect', return_value=[dict(LATEST, date='2024-01-02')]), \
                patch.object(spread, 'publish') as publish, patch('builtins.print') as output:
            spread.main()
        publish.assert_not_called()
        self.assertEqual(json.loads(output.call_args.args[0])['status'], 'dry-run')

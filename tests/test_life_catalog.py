import datetime as dt
import logging
import unittest
from unittest.mock import MagicMock, patch

from sources.life.catalog import parse_book_page, parse_movie_chart, box_in_yi
from sources.life.source import LifeSource
from sources.damai.catalog import BJT, event_time, parse_showstart_page
from sources.damai.source import DamaiSource


class LifeCatalogTests(unittest.TestCase):
    def test_snapshot_keeps_existing_push_summary_fields(self):
        source = LifeSource.__new__(LifeSource)
        data = {'tv_list': [{'name': 'A'}], 'show_list': [], 'douban_list': [], 'book_list': [{'name': 'B'}]}
        with patch.object(source, '_get_combined_data', return_value={}), patch.object(source, '_reuse_recent_snapshot', return_value=(data, {})), patch('sources.life.source.collect_netflix', return_value=({}, {})), patch('sources.life.source.collect_schedule', return_value=({}, {})), patch('sources.life.source.collect_rankings', return_value=({}, {})), patch('sources.life.source.collect_audience', return_value={}), patch('sources.life.source.enrich_ratings', side_effect=lambda payload, previous:payload):
            payload = source.collect_snapshot()
        self.assertEqual(payload['summary']['tvCount'], 1)
        self.assertEqual(payload['summary']['bookCount'], 1)
        self.assertEqual(payload['summary']['movieCount'], 0)

    def test_book_page_preserves_details_rating_period_and_subject_link(self):
        html = '''<div id="content"><h1>11月热门图书榜</h1></div><ul class="chart-dashed-list">
          <li class="media"><h2><a href="https://book.douban.com/subject/123/">Book A</a></h2>
          <p class="subject-abstract">Author / 2026-11 / Publisher</p>
          <p class="subject-rating"><span class="font-small">8.4</span><span class="ml8">(123人评价)</span></p>
          <div class="subject-tags"><span class="tag">连续上榜2个月</span><span class="tag">小说</span></div></li>
          <li class="media"><h2><a href="javascript:alert(1)">bad</a></h2></li></ul>'''
        items = parse_book_page(html, 'book_monthly')
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['author'], 'Author')
        self.assertEqual(items[0]['ratingCount'], '123')
        self.assertEqual(items[0]['period'], '11月热门图书榜')
        self.assertEqual(items[0]['category'], '小说')

    def test_movie_chart_uses_primary_title_not_aliases_or_sidebar(self):
        html = '''<div id="content"><div class="article"><table><tr class="item">
          <td><a class="nbg" href="https://movie.douban.com/subject/456/" title="Movie A"></a></td>
          <td><div class="pl2"><a>Movie A / Alias</a><p>2026 / Drama</p>
          <div class="star"><span class="rating_nums">8.6</span><span class="pl">(42人评价)</span></div></div></td>
          </tr></table></div></div>'''
        item = parse_movie_chart(html)[0]
        self.assertEqual(item['name'], 'Movie A')
        self.assertEqual(item['ratingCount'], '42')
        self.assertEqual(item['source'], 'movie_new')

    def test_box_office_units_are_normalized_not_discarded(self):
        self.assertEqual(box_in_yi('12.34亿'), '12.34')
        self.assertEqual(box_in_yi('9,876.50万'), '0.9877')
        self.assertEqual(box_in_yi('待公布'), '')
        self.assertEqual(box_in_yi('1234'), '')

    @patch('sources.life.source.load_dashboard_snapshot')
    def test_cache_expires_from_successful_fetch_not_republished_time(self, load):
        now = dt.datetime.now(dt.timezone.utc)
        old = (now - dt.timedelta(days=4)).isoformat()
        load.return_value = {'generatedAt': now.isoformat(), 'payload': {
            'movieNew': [{'name': 'old'}],
            'sourceStatus': {'movieNew': {'state': 'cached', 'updatedAt': old}},
        }}
        data, statuses = LifeSource.__new__(LifeSource)._reuse_recent_snapshot({'movie_new': []})
        self.assertEqual(data['movie_new'], [])
        self.assertEqual(statuses['movieNew']['state'], 'unavailable')

    @patch('sources.life.source.load_dashboard_snapshot')
    def test_cache_keeps_original_time_and_source_when_other_lists_refresh(self, load):
        now = dt.datetime.now(dt.timezone.utc)
        old = (now - dt.timedelta(days=1)).isoformat()
        load.return_value = {'generatedAt': now.isoformat(), 'payload': {
            'bookNew': [{'name': 'old', 'source': 'book_new'}],
            'sourceStatus': {'bookNew': {'state': 'cached', 'updatedAt': old}},
        }}
        _, statuses = LifeSource.__new__(LifeSource)._reuse_recent_snapshot({'book_new': [], 'movie_new': [{'name': 'new', 'source': 'movie_new'}]})
        self.assertEqual(statuses['bookNew']['updatedAt'], old)
        self.assertEqual(statuses['bookNew']['sourceLabel'], '豆瓣 · 新书速递')
        self.assertEqual(statuses['movieNew']['state'], 'fresh')

    def test_failed_box_office_does_not_substitute_a_movie_recommendation(self):
        source = LifeSource.__new__(LifeSource)
        fake_ak = MagicMock()
        fake_ak.movie_boxoffice_realtime.side_effect = RuntimeError('offline')
        with patch.object(source, '_get_public_movie_daily', return_value=[]), patch.dict('sys.modules', {'akshare': fake_ak}), patch.object(source, '_get_douban_collection') as douban:
            self.assertEqual(source._get_movie_realtime(), [])
            douban.assert_not_called()


class ShowStartCatalogTests(unittest.TestCase):
    def test_public_listing_parses_without_hydration_and_rejects_bad_date(self):
        html = '''<a class="show-item" href="/event/123"><div class="title">Show A</div>
          <div class="time">时间：2026/12/08 20:00</div><div class="price">价格：¥128起</div>
          <div class="addr">[成都]Venue A</div></a>'''
        items, understood = parse_showstart_page(html, '成都')
        self.assertTrue(understood)
        self.assertEqual(items[0]['site'], 'Venue A')
        self.assertEqual(items[0]['price'], '128起')
        self.assertEqual(items[0]['link'], 'https://www.showstart.com/event/123')
        self.assertEqual(event_time(items[0]['raw_time']).utcoffset(), dt.timedelta(hours=8))
        self.assertIsNone(event_time('2026/02/30 20:00'))
        self.assertFalse(parse_showstart_page('<title>Access denied</title>', '成都')[1])

    @patch('sources.damai.source.enrich_events', side_effect=lambda events, previous: events)
    @patch('sources.damai.source.load_dashboard_snapshot')
    def test_partial_city_failure_keeps_only_unexpired_original_city_data(self, load, enrich):
        now = dt.datetime.now(dt.timezone.utc)
        future = (now + dt.timedelta(days=1)).astimezone(BJT).strftime('%Y/%m/%d %H:%M')
        old = (now - dt.timedelta(days=1)).isoformat()
        load.return_value = {'generatedAt': now.isoformat(), 'payload': {
            'events': [{'id': '2', 'title': 'Xian', 'city': '西安', 'time': future}],
            'sourceStatus': {'西安': {'updatedAt': old}},
        }}
        source = DamaiSource.__new__(DamaiSource)
        source.cities_config = {'chengdu': '28', 'xian': '29'}
        source.city_name_map = {'chengdu': '成都', 'xian': '西安'}
        source._snapshot_city_success = {'成都'}
        source._snapshot_events = [{'id': '1', 'title': 'Chengdu', 'city': '成都', 'time': future}]
        payload = source._build_snapshot()
        self.assertEqual(len(payload['events']), 2)
        self.assertEqual(payload['sourceStatus']['西安']['updatedAt'], old)
        self.assertEqual(payload['sourceStatus']['西安']['state'], 'cached')
        self.assertEqual(payload['sourceStatus']['成都']['state'], 'fresh')

    def test_snapshot_only_never_reads_or_updates_delivery_markers(self):
        source = DamaiSource.__new__(DamaiSource)
        source.city_name_map = {'chengdu': '成都'}
        source.logger = logging.getLogger('test')
        source.force = False
        source._snapshot_events = []
        source._fetch_city_events = MagicMock(return_value=[])
        source._load_seen_ids = MagicMock(side_effect=AssertionError('delivery read'))
        source._save_seen_ids = MagicMock(side_effect=AssertionError('delivery write'))
        self.assertEqual(source._process_city('chengdu', '28', snapshot_only=True), [])
        source._load_seen_ids.assert_not_called()
        source._save_seen_ids.assert_not_called()


if __name__ == '__main__':
    unittest.main()

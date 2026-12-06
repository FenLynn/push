from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch
import requests

from sources.life.netflix import LISTS, parse_netflix_page, collect_netflix
from sources.life.schedule import parse_tvmaze, parse_mbc, collect_schedule

NOW = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)


def ranking(with_views=False):
    return '<span data-uia="top10-filters-week-select-selected">11/23/26 - 11/29/26</span><table>' + ''.join(
        f'<tr><td data-uia="top10-table-row-title"><span class="rank">{i:02}</span><button>Title {i}</button><img src="https://dnm.nflximg.net/a.jpg"></td>'
        '<td data-uia="top10-table-row-weeks">2</td>' +
        ('<td data-uia="top10-table-row-views">1,500,000</td>' if with_views else '') + '</tr>' for i in range(1, 11)) + '</table>'


class ProgrammeTests(unittest.TestCase):
    def test_season_rows_reuse_official_series_title_link(self):
        html=ranking().replace('Title 1</button>','Title 1: Season 2</button>')+'<div data-uia="top10-card"><span data-uia="top10-card-logo"><img alt="Title 1"></span><a data-uia="play-on-netflix-link" href="https://www.netflix.com/watch/12345678">Watch</a></div>'
        self.assertEqual(parse_netflix_page(html,'netflixTvEnglish')[0][0]['url'],'https://www.netflix.com/title/12345678')

    def test_country_chart_does_not_invent_views_or_ratings(self):
        items, period = parse_netflix_page(ranking(), 'netflixTvKR')
        self.assertEqual(period, '2026-11-23 — 2026-11-29')
        self.assertEqual(items[0]['weeks'], 2)
        self.assertNotIn('weeklyViews', items[0])
        self.assertNotIn('rate', items[0])
        self.assertEqual(parse_netflix_page(ranking(True), 'netflixTvEnglish')[0][0]['weeklyViews'], 1500000)
        with self.assertRaises(ValueError):
            parse_netflix_page('<h1>Access denied</h1>', 'netflixTvKR')

    def test_netflix_cache_retains_success_time_and_revalidates_conditionally(self):
        result, statuses = collect_netflix({}, now=NOW, fetcher=lambda *_: (parse_netflix_page(ranking(), 'netflixTvKR')[0], 'week', {'ETag': 'one'}))
        previous = {**result, 'sourceStatus': statuses}
        def no_request(*_):
            self.fail('fresh cache must not fetch')
        collect_netflix(previous, now=NOW + timedelta(hours=1), fetcher=no_request)
        calls = []
        def revalidate(key, headers):
            calls.append((key, headers))
            return None, '', {}
        _, new_status = collect_netflix(previous, now=NOW + timedelta(days=1), fetcher=revalidate)
        self.assertEqual(len(calls), len(LISTS))
        self.assertEqual(calls[0][1], {'If-None-Match': 'one'})
        self.assertEqual(new_status['netflixTvKR']['updatedAt'], statuses['netflixTvKR']['updatedAt'])
        def fail(*_):
            raise requests.Timeout()
        _, stale = collect_netflix(previous, now=NOW + timedelta(days=2), fetcher=fail)
        self.assertEqual(stale['netflixTvKR']['state'], 'cached')
        expired, _ = collect_netflix(previous, now=NOW + timedelta(days=15), fetcher=fail)
        self.assertEqual(expired['netflixTvKR'], [])

    def test_episode_timezone_and_date_only_times_are_not_fabricated(self):
        show = {'name': 'Drama', 'type': 'Scripted', 'network': {'name': 'SBS'}, 'schedule': {'days': ['Monday', 'Tuesday']}, 'summary': '<p>Real <b>story</b></p>', 'url': 'https://www.tvmaze.com/shows/1/drama'}
        episode = {'id': 1, 'show': show, 'season': 1, 'number': 2, 'airtime': '20:00', 'airstamp': '2026-12-05T20:00:00-05:00'}
        item = parse_tvmaze([episode], 'US')[0]
        self.assertEqual(item['startsAt'], '2026-12-06T09:00+08:00')
        self.assertEqual(item['slot'], '月火剧')
        self.assertEqual(item['intro'], 'Real story')
        webshow = {**show, 'network': None, 'webChannel': {'name': 'Netflix'}}
        date_only = {**episode, 'show': webshow, 'airtime': '', 'airdate': '2026-12-11', 'airstamp': '2026-12-11T12:00:00Z'}
        item = parse_tvmaze([date_only], 'Netflix')[0]
        self.assertEqual(item['startsAt'], '2026-12-11')
        self.assertFalse(item['timeKnown'])
        self.assertEqual(parse_tvmaze([{**episode, 'show': {**show, 'type': 'News'}}], 'US'), [])

    def test_mbc_filters_movies_and_reruns_and_preserves_episode(self):
        base = {'ScheduleDay': '20261207', 'StartTime': '1905', 'SubCategoryID': '1', 'Title': '일일드라마 가족관계증명서(95)'}
        items = parse_mbc([base, {**base, 'Title': '일일드라마 가족관계증명서(재,94)'}, {**base, 'Title': '영화 프리미어'}], '20261207')
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['name'], '가족관계증명서')
        self.assertEqual(items[0]['episode'], '第 95 集')
        self.assertEqual(items[0]['startsAt'], '2026-12-07T18:05+08:00')

    def test_chinese_schedule_uses_real_episode_dates_and_excludes_animation_and_imports(self):
        show = {'name':'Drama', 'type':'Scripted', 'language':'Chinese', 'webChannel':{'name':'Youku','country':{'code':'CN'}}, 'url':'https://www.tvmaze.com/shows/87067/a'}
        row = {'id':1,'show':show,'airdate':'2026-12-06','airtime':'12:00','airstamp':'2026-12-06T04:00:00Z'}
        rows = [row, {**row,'id':2,'show':{**show,'type':'Animation'}}, {**row,'id':3,'show':{**show,'language':'English'}}]
        items = parse_tvmaze(rows,'CN')
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]['region'],'CN')
        self.assertEqual(items[0]['startsAt'],'2026-12-06T12:00+08:00')
        self.assertEqual(items[0]['network'],'Youku')

    def test_day_cache_is_bounded_and_survives_beijing_midnight(self):
        calls = []
        def fetch(provider, date):
            calls.append((provider, date))
            return [{'id': f'{provider}:{date}', 'name': 'A', 'startsAt': date + 'T23:00+08:00', 'network': provider, 'region': provider}]
        schedule, _ = collect_schedule({}, fetcher=fetch, now=NOW)
        self.assertEqual(len(calls), 176, 'five rolling weeks include China and the US cross-date boundary')
        calls.clear()
        repeated, _ = collect_schedule({'tvSchedule': schedule}, fetcher=fetch, now=NOW + timedelta(hours=1))
        self.assertEqual(calls, [])
        self.assertEqual(len(repeated['entries']), len(schedule['entries']))
        midnight, _ = collect_schedule({'tvSchedule': schedule}, fetcher=fetch, now=NOW + timedelta(hours=14))
        self.assertEqual(len(calls), 35, 'a new Monday extends the rolling calendar by one cached week')
        self.assertTrue(all(date >= '2027-01-04' for _, date in calls), 'existing days are reused across midnight')
        calls.clear()
        collect_schedule({'tvSchedule': midnight}, fetcher=fetch, now=NOW + timedelta(days=1))
        self.assertEqual(len(calls), 36, 'only the near-term week needs a daily refresh')
        self.assertLessEqual(len(repeated['entries']), 1500)

    def test_calendar_keeps_actual_month_dates_without_large_description_fields(self):
        def fetch(provider, date):
            return [{'id':f'{provider}:{date}', 'name':'Drama', 'startsAt':date, 'region':provider, 'network':'SBS', 'intro':'Long text' * 1000, 'image':'https://static.tvmaze.com/poster.jpg'}]
        schedule, _ = collect_schedule({}, fetcher=fetch, now=NOW)
        self.assertEqual(schedule['calendarRange'], ['2026-11-30','2027-01-03'])
        self.assertTrue(any(item['startsAt']=='2026-12-31' for item in schedule['entries']))
        self.assertTrue(all('intro' not in item and 'image' not in item for item in schedule['entries']))
        january, _ = collect_schedule({'tvSchedule':schedule}, fetcher=fetch, now=datetime(2027,1,1,tzinfo=timezone.utc))
        self.assertTrue(any(item['startsAt']=='2026-12-06' for item in january['entries']), 'previous collected month stays available')

    def test_entry_limit_prioritizes_current_week_without_claiming_complete_day_caches(self):
        def fetch(provider, date):
            return [{'id':f'{provider}:{date}', 'name':'Drama', 'startsAt':date, 'region':provider, 'network':'SBS'}]
        with patch('sources.life.schedule.MAX_ENTRIES',8):
            schedule, status = collect_schedule({},fetcher=fetch,now=NOW)
        self.assertEqual(len(schedule['entries']),8)
        self.assertTrue(all(item['startsAt'] in schedule['dates'] for item in schedule['entries']))
        self.assertTrue(schedule['truncated'])
        self.assertEqual(status['state'],'cached')
        self.assertTrue(any(meta['state']=='cached' for meta in schedule['days'].values()))

    def test_chinese_source_failure_reuses_cache_without_changing_its_success_time(self):
        def fetch(provider,date):
            return [{'id':f'{provider}:{date}','name':'Drama','startsAt':date,'region':provider,'network':'Youku'}]
        initial,_=collect_schedule({},fetcher=fetch,now=NOW)
        def fail_cn(provider,date):
            if provider=='CN': raise requests.Timeout()
            return fetch(provider,date)
        result,_=collect_schedule({'tvSchedule':initial},fetcher=fail_cn,now=NOW+timedelta(days=1))
        self.assertEqual(result['sources']['CN']['state'],'cached')
        self.assertEqual(result['sources']['CN']['updatedAt'],initial['sources']['CN']['updatedAt'])
        self.assertTrue(any(item['region']=='CN' for item in result['entries']))


if __name__ == '__main__':
    unittest.main()

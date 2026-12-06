from datetime import datetime, timedelta, timezone
from time import monotonic
from unittest import TestCase
from unittest.mock import patch
import requests
from sources.life.drama_details import douban_match, search_match, fetch_title, enrich_schedule

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)
SEED = {'name': 'Example', 'url': 'https://www.tvmaze.com/shows/999999/example', 'region': 'KR', 'network': 'SBS', 'startsAt': '2026-12-06'}
ORIGIN = {'originalName': 'Example', 'year': '2026', 'countryCode': 'KR'}
DETAIL = {'title': '示例剧', 'original_title': 'Example', 'year': '2026', 'is_tv': True, 'countries': ['韩国'], 'intro': '可靠的中文简介', 'actors': [{'name': '主演甲'}], 'pic': {'large': 'https://img3.doubanio.com/a.jpg'}}


class DramaDetailsTests(TestCase):
    def test_same_name_remakes_seasons_movies_and_wrong_countries_are_rejected(self):
        self.assertTrue(douban_match(DETAIL, ORIGIN))
        self.assertFalse(douban_match({**DETAIL, 'year': '2025'}, ORIGIN))
        self.assertFalse(douban_match({**DETAIL, 'countries': ['美国']}, ORIGIN))
        self.assertFalse(douban_match({**DETAIL, 'is_tv': False}, ORIGIN))
        self.assertFalse(douban_match({**DETAIL, 'original_title': 'Example Season 2'}, ORIGIN))
        self.assertTrue(douban_match({**DETAIL, 'original_title': '다른 이름', 'aka': ['Example']}, ORIGIN))

    def test_ambiguous_results_never_choose_the_first_hit(self):
        def request(url, params=None):
            if '/search/' in url:
                return {'items': [{'target_type': 'tv', 'target': {'id': str(i), 'year': '2026'}} for i in (1, 2)]}
            return DETAIL
        self.assertIsNone(search_match('Example', ORIGIN, request))

    def test_verified_chinese_details_survive_refresh_and_source_failure(self):
        old = {**ORIGIN, 'nameZh': '示例剧', 'intro': '保留中文', 'actors': ['中文主演'], 'originUpdatedAt': '2020-01-01T00:00:00Z'}
        def request(url, params=None):
            if 'tvmaze.com/shows/999999' in url and not url.endswith('/akas'):
                return {'name': 'Example', 'premiered': '2026-01-01', 'summary': '<p>English</p>', '_embedded': {'cast': [{'person': {'name': 'English Actor'}}]}}
            raise requests.HTTPError()
        result = fetch_title(SEED, old, NOW, monotonic() + 5, request)
        self.assertEqual(result['intro'], '保留中文')
        self.assertEqual(result['actors'], ['中文主演'])
        self.assertEqual(result['matchState'], 'cached')

    def test_verified_match_supplies_chinese_title_cast_and_original(self):
        def request(url, params=None):
            if '/search/' in url:
                return {'items': [{'target_type': 'tv', 'target': {'id': '123', 'year': '2026'}}]}
            return DETAIL
        result = fetch_title(SEED, {**ORIGIN, 'originUpdatedAt': NOW.isoformat()}, NOW, monotonic() + 5, request)
        self.assertEqual(result['nameZh'], '示例剧')
        self.assertEqual(result['originalName'], 'Example')
        self.assertEqual(result['actors'], ['主演甲'])
        self.assertEqual(result['canonicalId'], 'douban:123')

    def test_shared_catalog_is_cached_and_deduplicated_with_bounded_work(self):
        entries = [dict(SEED) for _ in range(30)] + [{**SEED, 'url': 'https://www.tvmaze.com/shows/999998/other', 'name': 'Other'}]
        calls = []
        def fetch(seed, old, now, deadline):
            calls.append(seed['name'])
            return {'originalName': seed['name'], 'matchState': 'unmatched', 'localizationAttemptedAt': now.isoformat()}
        with patch('sources.life.drama_details.VERIFIED_NAMES', {}):
            result = enrich_schedule({'entries': entries}, {}, now=NOW, fetcher=fetch, budget=1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(result['catalog']), 1)
            self.assertTrue(all('intro' not in entry for entry in entries))
            calls.clear()
            enrich_schedule({'entries': entries[:30]}, {'tvSchedule': result}, now=NOW + timedelta(days=1), fetcher=fetch)
            self.assertEqual(calls, [])

    def test_failed_live_refresh_preserves_existing_verified_match(self):
        old = {'nameZh': '示例剧', 'matchState': 'matched', 'localizationAttemptedAt': '2020-01-01T00:00:00Z'}
        def fail(*args): raise requests.Timeout()
        result = enrich_schedule({'entries': [dict(SEED)]}, {'tvSchedule': {'catalog': {'tvmaze:999999': old}}}, now=NOW, fetcher=fail)
        self.assertEqual(result['catalog']['tvmaze:999999']['nameZh'], '示例剧')
        self.assertEqual(result['catalog']['tvmaze:999999']['matchState'], 'cached')

    def test_native_chinese_alias_is_cached_when_douban_is_unavailable(self):
        def request(url, params=None):
            if url.endswith('/akas'):
                return [{'name':'不为人知的故事','country':{'code':'CN'}}]
            raise requests.HTTPError()
        old={**ORIGIN,'countryCode':'CN','originUpdatedAt':NOW.isoformat()}
        result=fetch_title({**SEED,'region':'CN'},old,NOW,monotonic()+5,request)
        self.assertEqual(result['nameZh'],'不为人知的故事')
        self.assertEqual(result['titleSource'],'TVmaze 中文别名')
        self.assertNotIn('doubanId',result)

    def test_chinese_search_prefers_native_name_and_verified_douban_metadata(self):
        queries=[]
        def request(url, params=None):
            if url.endswith('/akas'): return [{'name':'示例剧','country':{'code':'CN'}}]
            if '/search/' in url:
                queries.append(params['q'])
                return {'items':[{'target_type':'tv','target':{'id':'123','year':'2026'}}]}
            return {**DETAIL,'countries':['中国大陆']}
        result=fetch_title({**SEED,'region':'CN'},{**ORIGIN,'countryCode':'CN','originUpdatedAt':NOW.isoformat()},NOW,monotonic()+5,request)
        self.assertEqual(queries,['示例剧'])
        self.assertEqual(result['titleSource'],'豆瓣')
        self.assertEqual(result['actors'],['主演甲'])

    def test_verified_id_refresh_reuses_one_detail_request_and_keeps_chinese_fields(self):
        old={**ORIGIN,'nameZh':'示例剧','doubanId':'123','originUpdatedAt':NOW.isoformat(),'intro':'中文简介','actors':['中文主演'],'genres':'剧情'}
        calls=[]
        def request(url,params=None):
            calls.append(url)
            return {**DETAIL,'intro':'Foreign introduction','actors':[{'name':'English Actor'}],'genres':['Drama'],'rating':{'value':8.3,'count':120}}
        result=fetch_title(SEED,old,NOW,monotonic()+5,request)
        self.assertEqual(len(calls),1)
        self.assertEqual(result['intro'],'中文简介')
        self.assertEqual(result['actors'],['中文主演'])
        self.assertEqual(result['doubanRate'],8.3)
        self.assertEqual(result['doubanRatingCount'],120)

import io
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock, patch
from sources.life.imdb import read_ratings, collect_imdb
from sources.life.ratings import resolve_title, enrich_ratings, netflix_metadata
from sources.life.metrics import attach_metrics

NOW=datetime(2026,12,6,12,tzinfo=timezone.utc)


class RatingsTests(TestCase):
    @patch('sources.life.ratings.requests.get')
    def test_netflix_year_is_read_from_official_structured_metadata(self,get):
        response=Mock();get.return_value.__enter__.return_value=response
        response.iter_content.return_value=[b'<script type="application/ld+json">{"@type":"TVSeries","startDate":"2026-1-1"}</script>']
        self.assertEqual(netflix_metadata('https://www.netflix.com/title/81983578'),{'kind':'tv','year':'2026'})
        self.assertEqual(netflix_metadata('https://evil.example/title/1'),{})

    def test_official_dataset_retains_only_requested_valid_ratings(self):
        text='tconst\taverageRating\tnumVotes\ntt0000001\t8.3\t1200\ntt0000002\t9.1\t3\ntt0000003\t0\t0\n'
        self.assertEqual(read_ratings(io.StringIO(text),{'tt0000001','tt0000003'}),{'tt0000001':{'value':8.3,'votes':1200}})
        with self.assertRaises(ValueError):read_ratings(io.StringIO('unexpected headers\n'),set())

    def test_dataset_cache_avoids_repeated_downloads_and_expires_without_fake_zeroes(self):
        first=collect_imdb({'tt0000001'},{},fetcher=lambda ids,old:{'entries':{'tt0000001':{'value':8.3,'votes':2}},'dataDate':'2026-12-06'},now=NOW)
        collect_imdb({'tt0000001'},{'imdbRatings':first},fetcher=lambda *_:self.fail('fresh cache'),now=NOW+timedelta(hours=1))
        def fail(*_):raise ValueError('offline')
        cached=collect_imdb({'tt0000001'},{'imdbRatings':first},fetcher=fail,now=NOW+timedelta(days=1))
        self.assertEqual(cached['updatedAt'],first['updatedAt'])
        self.assertEqual(collect_imdb({'tt0000001'},{'imdbRatings':first},fetcher=fail,now=NOW+timedelta(days=8))['entries'],{})

    def test_netflix_season_keeps_douban_season_and_imdb_whole_series_separate(self):
        def request(url,params=None):
            if 'subject_suggest' in url:return [{'id':'123','title':'中文剧 第二季','sub_title':'Example','episode':'8','year':'2024'}]
            if '/movie/123' in url:return {'id':'123','title':'中文剧 第二季','original_title':'Example','is_tv':True,'year':'2024','rating':{'value':8.4,'count':1200},'intro':'中文简介'}
            return [{'show':{'name':'Example','premiered':'2020-01-01','externals':{'imdb':'tt0000001'}}}]
        result=resolve_title({'name':'Example: Season 2','source':'netflix','year':'2024'},'tv',request=request)
        self.assertEqual(result['doubanId'],'123');self.assertEqual(result['doubanRate'],8.4);self.assertEqual(result['imdbId'],'tt0000001')
        first=resolve_title({'name':'Example: Season 1','source':'netflix','year':'2024'},'tv',request=request)
        self.assertNotIn('doubanId',first)

    def test_remakes_and_title_types_cannot_be_silently_matched(self):
        def request(url,params=None):
            if 'subject_suggest' in url:return []
            return [{'show':{'name':'Same','premiered':str(year),'externals':{'imdb':f'tt000000{year%10}'}}} for year in (2014,2025)]
        self.assertNotIn('imdbId',resolve_title({'name':'Same','source':'netflix'},'tv',request=request))
        self.assertEqual(resolve_title({'name':'Movie','year':'2026'},'movie',request=lambda *_:[{'id':'1','sub_title':'Movie','year':'2026','episode':'10'}]),{})

    def test_netflix_official_year_rejects_older_series_with_same_name(self):
        def request(url,params=None):
            if 'subject_suggest' in url:return []
            return [{'show':{'name':'The Body','premiered':'2018-01-01','externals':{'imdb':'tt0000001'}}}]
        result=resolve_title({'name':'The Body: Season 1','source':'netflix','url':'https://www.netflix.com/title/81983578'},'tv',request=request,metadata_fetcher=lambda _: {'kind':'tv','year':'2026'})
        self.assertNotIn('imdbId',result)

    def test_resolution_budget_and_success_timestamps_survive_transient_failure(self):
        calls=[]
        def resolver(item,kind):
            calls.append(item['name']);return {'doubanId':'123','doubanUrl':'https://movie.douban.com/subject/123/','doubanRate':8.5,'imdbId':'tt0000001'}
        def imdb(ids,old,now=None):return {'entries':{'tt0000001':{'value':9.0,'votes':3}},'updatedAt':NOW.isoformat(),'dataDate':'2026-12-06'}
        p=enrich_ratings({'netflixTvEnglish':[{'name':'A','source':'netflix'},{'name':'B','source':'netflix'}]}, {},resolver=resolver,imdb_collector=imdb,now=NOW,budget=1)
        self.assertEqual(calls,['A']);self.assertEqual(p['netflixTvEnglish'][0]['imdbRating'],9.0)
        again=enrich_ratings({'netflixTvEnglish':[{'name':'A','source':'netflix'}]},p,resolver=lambda *_:self.fail('fresh cache'),imdb_collector=imdb,now=NOW+timedelta(hours=1))
        self.assertEqual(again['netflixTvEnglish'][0]['doubanRate'],8.5)
        m=attach_metrics(again)['netflixTvEnglish'][0]['metrics']
        self.assertEqual([row['kind'] for row in m],['douban','imdb'])
        self.assertIn('全剧',m[1]['basis'])

    def test_hot_movies_and_showing_lists_share_box_metrics(self):
        p={'boxReal':[{'name':'A','box':'120','total':'5','totalUnit':'亿元'}],'doubanList':[{'name':'A'}],'movieShowing':[{'name':'A'}]}
        p=attach_metrics(p)
        self.assertEqual(p['doubanList'][0]['metrics'],p['movieShowing'][0]['metrics'])

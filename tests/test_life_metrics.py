from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock, patch
import requests
from sources.life.metrics import attach_metrics, parse_nielsen, parse_cn_ratings, collect_audience
from sources.life.rankings import collect_rankings, EXTRA_LISTS
from sources.life.localization import prefer_chinese

NOW=datetime(2026,12,6,10,tzinfo=timezone.utc)


class LifeMetricsTests(TestCase):
    @patch('requests.get')
    def test_official_heat_page_fallback_preserves_metric_and_does_not_supply_variety_data(self, get):
        from sources.life.source import LifeSource
        blocked = Mock(); blocked.raise_for_status.side_effect = requests.HTTPError()
        page = Mock(text='<tr class="body-row"><td><p class="video-name">中文剧</p><p class="web-info">腾讯视频</p></td><td class="heat-num">7381.90</td></tr>')
        get.side_effect = [blocked, page]
        items = LifeSource()._get_maoyan_web_heat(0)
        self.assertEqual(items[0]['name'], '中文剧')
        self.assertEqual(items[0]['hot'], '7381.90')
        self.assertEqual(items[0]['rate'], '')
        self.assertEqual(items[0]['source'], 'maoyan-web-heat')
        get.reset_mock(); get.side_effect = [blocked]
        self.assertEqual(LifeSource()._get_maoyan_web_heat(2), [])
        self.assertEqual(get.call_count, 1)

    def test_metrics_keep_units_dates_and_sources_without_guessing_missing_total_unit(self):
        d={'boxReal':[{'name':'Film','box':'1.2','total':'12','totalUnit':'亿元','dataDate':'2026-12-05'}],
           'movieShowing':[{'name':'Film','rate':'8.2'}], 'sourceStatus':{'boxReal':{'sourceLabel':'Source','sourceUrl':'https://m.sme-gov.cn/dataset/movie.html','updatedAt':NOW.isoformat()}}}
        result=attach_metrics(d)['movieShowing'][0]['metrics']
        self.assertEqual([(m['label'],m['unit']) for m in result],[('当日票房','万元'),('累计票房','亿元')])
        self.assertEqual(result[0]['dataDate'],'2026-12-05')
        d['boxReal'][0].pop('totalUnit')
        self.assertEqual(len(attach_metrics(d)['movieShowing'][0]['metrics']),1)

    def test_reruns_wrong_population_and_season_confusion_are_rejected(self):
        base={'success':True,'market':'전국','target':'household','variable':'rating','date':'2026-12-05','ch_group':1,
              'data':[{'program':'SBS금토드라마(굿파트너2)','channel':'SBS','value':14.6},{'program':'SBS금토드라마(굿파트너2<재>)','channel':'SBS','value':4.9}]}
        rows=parse_nielsen(base);self.assertEqual(len(rows),1);self.assertEqual(rows[0]['name'],'굿파트너2')
        with self.assertRaises(ValueError):parse_nielsen({**base,'target':'individual'})
        item={'nameZh':'好搭档','originalName':'Good Partner','aliases':['굿파트너'],'countryCode':'KR'}
        payload={'tvSchedule':{'entries':[{'showKey':'a','network':'SBS'}],'catalog':{'a':item}},'audience':{'KR':{'entries':rows,'sourceLabel':'Nielsen Korea','updatedAt':NOW.isoformat()}}}
        self.assertEqual(attach_metrics(payload)['tvSchedule']['catalog']['a']['metrics'],[])
        item['aliases']=['굿파트너2'];self.assertEqual(attach_metrics(payload)['tvSchedule']['catalog']['a']['metrics'][0]['value'],14.6)

    def test_ambiguous_multiple_sessions_and_different_channels_do_not_choose_a_maximum(self):
        row={'name':'Example','network':'JTBC','value':3.1,'dataDate':'2026-12-05'}
        p={'tvSchedule':{'entries':[{'showKey':'a','network':'JTBC'}],'catalog':{'a':{'originalName':'Example','countryCode':'KR'}}},'audience':{'KR':{'entries':[row,{**row,'value':4.0}]}}}
        self.assertEqual(attach_metrics(p)['tvSchedule']['catalog']['a']['metrics'],[])
        p['audience']['KR']['entries']=[{**row,'network':'tvN'}]
        self.assertEqual(attach_metrics(p)['tvSchedule']['catalog']['a']['metrics'],[])

    def test_chinese_program_episode_suffix_matches_only_exact_titles(self):
        html='<tr class="body-row"><td><p class="video-name">此刻的生活5 6</p><p class="web-info">CCTV-8</p></td><td><div class="attention-wrap">2.5449</div></td></tr>'
        rows=parse_cn_ratings(html)
        p={'tvSchedule':{'entries':[{'showKey':'a','network':'CCTV-8'}],'catalog':{'a':{'nameZh':'此刻的生活','countryCode':'CN'}}},'audience':{'CN':{'entries':rows,'sourceUrl':'https://piaofang.maoyan.com/tv-viewing','updatedAt':NOW.isoformat()}}}
        m=attach_metrics(p)['tvSchedule']['catalog']['a']['metrics'][0]
        self.assertEqual(m['value'],2.5449);self.assertEqual(m['label'],'猫眼实时收视率');self.assertEqual(m['dataDate'],'')
        p['audience']['CN']['entries'][0]['name']='此刻的生活2'
        self.assertEqual(attach_metrics(p)['tvSchedule']['catalog']['a']['metrics'],[])

    def test_audience_cache_keeps_its_success_timestamp_on_failure_and_expires(self):
        first=collect_audience({},fetcher=lambda region:[{'name':region}],now=NOW)
        collect_audience({'audience':first},fetcher=lambda _:self.fail('fresh cache should not request'),now=NOW+timedelta(hours=1))
        def fail(_):raise requests.Timeout()
        cached=collect_audience({'audience':first},fetcher=fail,now=NOW+timedelta(days=1))
        self.assertEqual(cached['KR']['state'],'cached');self.assertEqual(cached['KR']['updatedAt'],first['KR']['updatedAt'])
        self.assertEqual(collect_audience({'audience':first},fetcher=fail,now=NOW+timedelta(days=4))['KR']['entries'],[])

    def test_rankings_are_bounded_cached_and_keep_provenance_when_failed(self):
        result,status=collect_rankings({},fetcher=lambda collection:[{'name':collection}],now=NOW)
        self.assertEqual(len(result),len(EXTRA_LISTS))
        previous={**result,'sourceStatus':status}
        collect_rankings(previous,fetcher=lambda _:self.fail('fresh cache should not request'),now=NOW+timedelta(hours=1))
        def fail(_):raise requests.Timeout()
        _,cached=collect_rankings(previous,fetcher=fail,now=NOW+timedelta(days=1))
        self.assertEqual(cached['movieWeekly']['updatedAt'],status['movieWeekly']['updatedAt'])

    def test_chinese_fields_survive_original_language_refresh_and_ambiguous_names_stay_original(self):
        self.assertEqual(prefer_chinese('中文简介','Original text'),'中文简介')
        self.assertEqual(prefer_chinese('Old English','New English'),'New English')
        p={'tvSchedule':{'catalog':{'a':{'nameZh':'中文剧','originalName':'Example','intro':'中文简介','canonicalId':'douban:1'},'b':{'nameZh':'另一部','originalName':'Example','canonicalId':'douban:2'}}},'netflixTvEnglish':[{'name':'Example','source':'netflix'}]}
        self.assertEqual(attach_metrics(p)['netflixTvEnglish'][0]['name'],'Example')
        p['tvSchedule']['catalog'].pop('b')
        row=attach_metrics(p)['netflixTvEnglish'][0]
        self.assertEqual(row['name'],'中文剧');self.assertEqual(row['originalName'],'Example');self.assertEqual(row['intro'],'中文简介')

    def test_same_douban_id_reuses_rating_without_a_new_request(self):
        p={'tvKorean':[{'name':'中文剧','url':'https://movie.douban.com/subject/123/','rate':8.5,'ratingCount':1600}],
           'sourceStatus':{'tvKorean':{'updatedAt':NOW.isoformat()}},
           'tvSchedule':{'catalog':{'a':{'nameZh':'中文剧','canonicalId':'douban:123','doubanUrl':'https://movie.douban.com/subject/123/','countryCode':'KR'}}}}
        item=attach_metrics(p)['tvSchedule']['catalog']['a']
        self.assertEqual(item['metrics'][0]['value'],8.5)
        self.assertEqual(item['metrics'][0]['source'],'豆瓣')
        self.assertIn('1600',item['metrics'][0]['basis'])

    def test_cross_list_rating_links_to_verified_douban_entry_instead_of_netflix(self):
        p={'tvKorean':[{'name':'中文剧','aliases':['Example'],'url':'https://movie.douban.com/subject/123/','rate':8.5}],
           'netflixTvEnglish':[{'name':'Example','url':'https://www.netflix.com/title/12345678','source':'netflix'}]}
        item=attach_metrics(p)['netflixTvEnglish'][0]
        self.assertEqual(item['name'],'中文剧')
        self.assertEqual(item['metrics'][0]['sourceUrl'],'https://movie.douban.com/subject/123/')

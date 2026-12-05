import unittest
from datetime import datetime, timezone
from sources.life.catalog import image_url, parse_movie_chart
from sources.life.details import enrich_lists, identity, parse_details
from sources.damai.catalog import parse_showstart_page
from sources.damai.details import enrich_events


class DetailsTests(unittest.TestCase):
    def test_links_are_urls_only_and_domain_bounded(self):
        self.assertEqual(image_url('data:image/png;base64,AAAA'), '')
        self.assertEqual(image_url('https://img3.doubanio.com.evil.test/a.jpg'), '')
        self.assertEqual(image_url('https://u:p@img3.doubanio.com/a.jpg'), '')
        self.assertEqual(image_url('//s2.showstart.com/a.jpg'), 'https://s2.showstart.com/a.jpg')
        self.assertIsNone(identity({'id': '123', 'source': 'maoyan-yearly'}))

    def test_description_budget_deduplication_and_cache_survive_failures(self):
        first={'id':'1','name':'A','url':'https://movie.douban.com/subject/1/'}
        calls=[]
        def fetch(key):
            calls.append(key)
            return {'image':'https://img3.doubanio.com/a.jpg','intro':'Real introduction'}
        result=enrich_lists({'a':[dict(first)],'b':[dict(first)],'c':[dict(first,id='2',url='https://movie.douban.com/subject/2/')]},{},fetcher=fetch,budget=1)
        self.assertEqual(calls,[('movie','1')])
        self.assertEqual(result['b'][0]['intro'],'Real introduction')
        previous={'movieNew':result['a']}
        calls.clear()
        again=enrich_lists({'a':[dict(first)]},previous,fetcher=fetch)
        self.assertEqual(calls,[])
        self.assertEqual(again['a'][0]['intro'],'Real introduction')
        old=dict(result['a'][0],detailUpdatedAt='2026-01-01T00:00:00Z',detailAttemptedAt='2026-01-01T00:00:00Z')
        failed=enrich_lists({'a':[dict(first)]},{'a':[old]},fetcher=lambda _: {})['a'][0]
        self.assertEqual(failed['intro'],'Real introduction')
        self.assertEqual(failed['detailUpdatedAt'],'2026-01-01T00:00:00Z')

    def test_detail_parser_retains_real_metadata_as_plain_text(self):
        data=parse_details({'intro':'Actual story','pic':{'large':'https://img3.doubanio.com/a.jpg'},'directors':[{'name':'Director'}],'genres':['Drama'],'year':'2026'})
        self.assertEqual(data['creators'],'Director')
        self.assertEqual(data['intro'],'Actual story')

    def test_show_posters_are_read_without_executing_javascript(self):
        html=r'''<a class="show-item" href="/event/123"><div class="title">A</div><div class="time">2026/12/08 20:00</div></a><script>window.__NUXT__={listData:[{id:123,title:"A",poster:"https:\u002F\u002Fs2.showstart.com\u002Fa.jpg"}]};throw 'must not run';</script>'''
        items,_=parse_showstart_page(html,'成都')
        self.assertEqual(items[0]['img'],'https://s2.showstart.com/a.jpg')
        now=datetime.now(timezone.utc).isoformat()
        rows=enrich_events([{'id':'123'}],[{'id':'123','intro':'Cached','detailUpdatedAt':now}],fetcher=lambda _: self.fail('fresh cache must not request'))
        self.assertEqual(rows[0]['intro'],'Cached')


if __name__=='__main__': unittest.main()

import unittest
from unittest.mock import patch

from core.estate_core_sources import parse_prices
from core.estate_price_history import discover_price_articles, article_identity, CITY_NAMES


CITIES = ['成都', '西安'] + sorted(CITY_NAMES - {'成都', '西安', '襄樊'})


def table(label, values, cities=CITIES):
    return '<p>' + label + '</p><table>' + ''.join('<tr><td>' + city + '</td>' +
        ''.join('<td>' + str(v) + '</td>' for v in values) + '</tr>' for city in cities) + '</table>'


def document(content, year=2014):
    return f'<title>{year}年1月份70个大中城市住宅销售价格变动情况</title><div id="zoom">{content}</div>'


class PriceHistoryTests(unittest.TestCase):
    def test_old_inclusive_new_housing_is_not_commodity_housing(self):
        content = table('新建住宅价格指数', [101, 120, 150])
        content += table('新建商品住宅价格指数', [99, 95, 110])
        content += table('二手住宅价格指数', [98, 94, 108])
        releases = list(parse_prices(document(content), 'https://www.stats.gov.cn/test'))
        values = {r['metric']: r['value'] for r in releases[1]['records']}
        self.assertEqual(values['new_home_yoy'], 95)
        self.assertEqual(values['second_hand_yoy'], 94)
        self.assertEqual(len(values), 4)  # No fabricated area-band history.

    def test_split_area_tables_and_comparison_periods(self):
        content = table('新建商品住宅销售价格指数', [100, 102, 103])
        content += table('二手住宅销售价格指数', [99, 96, 97])
        for kind in ['新建商品住宅', '二手住宅']:
            for cities in [CITIES[:35], CITIES[35:]]:
                content += table(kind + '销售价格分类指数', [98, 91, 80, 99, 92, 81, 100, 93, 82], cities)
        releases = list(parse_prices(document(content, 2026), 'https://www.stats.gov.cn/test'))
        values = {r['metric']: r['value'] for r in releases[1]['records']}
        self.assertEqual(len(values), 16)
        self.assertEqual(values['second_hand_le90_yoy'], 91)
        self.assertEqual(values['second_hand_90_144_yoy'], 92)
        self.assertEqual(values['new_home_gt144_mom'], 100)
        self.assertAlmostEqual(next(r['value'] for r in releases[0]['records'] if r['metric'] == 'second_house_le90_yoy'), -9)
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            list(parse_prices(document(content.replace('<td>' + CITIES[-1] + '</td>', '<td></td>', 1)), 'u'))

    def test_footnote_star_and_missing_value(self):
        content = table('新建商品住宅价格指数', [100, 102], [c + '*' for c in CITIES])
        content += table('二手住宅价格指数', [99, 96])
        self.assertEqual(len(list(parse_prices(document(content), 'u'))), 3)
        with self.assertRaises(ValueError):
            list(parse_prices(document(content.replace('<td>102</td>', '<td>--</td>', 1)), 'u'))

    def test_official_no_transaction_marker_does_not_drop_other_prices_or_become_zero(self):
        content = table('新建商品住宅价格指数', [100, 102]) + table('二手住宅价格指数', [99, 96])
        content += table('新建商品住宅分类价格指数', ['—', 98, '-', 99, 100, '-'])
        content += table('二手住宅分类价格指数', [100, 95, 101, 96, 102, 97])
        releases = list(parse_prices(document(content), 'u'))
        national = {r['metric']: r['value'] for r in releases[0]['records']}
        self.assertNotIn('new_house_le90_rise_share', national)
        self.assertEqual(national['new_house_le90_yoy'], -2)
        city = {r['metric']: r['value'] for r in releases[1]['records']}
        self.assertNotIn('new_home_le90_mom', city)
        self.assertEqual(city['new_home_le90_yoy'], 98)

    def test_month_identity_includes_special_2016_title(self):
        self.assertEqual(article_identity('2016年11月份70个大中城市及11月下半月一线和热点二线城市住宅销售价格变动情况'), '2016-11')
        self.assertIsNone(article_identity('2010年12月份70个大中城市住宅销售价格变动情况'))

    def test_search_only_discovers_allowlisted_urls_not_observations(self):
        class Response:
            status_code = 200
            def raise_for_status(self): pass
            def json(self):
                return {'totalHits': 3, 'resultDocs': [{'data': {'titleO': title, 'url': url}} for title, url in [
                    ('2011年1月份70个大中城市住宅销售价格变动情况', 'http://www.stats.gov.cn/sj/zxfb/2011/a.html'),
                    ('2011年1月份70个大中城市住宅销售价格变动情况', 'https://www.stats.gov.cn/xxgk/a.html'),
                    ('2011年2月份70个大中城市住宅销售价格变动情况', 'https://example.com/a.html')]]}
        class Session:
            def post(self, *args, **kwargs): return Response()
        results = discover_price_articles(Session())
        self.assertEqual(results, [('2011-01', '2011年1月份70个大中城市住宅销售价格变动情况', 'https://www.stats.gov.cn/sj/zxfb/2011/a.html')])


if __name__ == '__main__':
    unittest.main()

import unittest
from core.chengdu_public import parse_chengdu_regions, parse_chengdu
from core.chengdu_public import PUBLIC_PAGE
from scripts.verify_chengdu_relay import published_observations


def item(region, count, area):
    return {'region_type': region, 'dated': '2026-12-11', 'spf_countnum': count,
        'clf_countnum': count * 2, 'spf_area': area, 'clf_area': area * 2,
        'spf_totalarea': 99999, 'clf_totalarea': 88888}


class RegionalTests(unittest.TestCase):
    def setUp(self):
        self.rows = [item('全市', 3, 300.5), item('中心城区', 1, 100.2), item('郊区新城', 2, 200.3)]

    def test_explicit_regions_are_separate_residential_series(self):
        result = parse_chengdu_regions(self.rows)
        self.assertEqual(len(result), 8)
        self.assertEqual(next(r['value'] for r in result if r['metric'] == 'central_newhome_area'), 100.2)
        self.assertEqual(next(r['value'] for r in result if r['metric'] == 'suburban_secondhand_count'), 4)
        self.assertEqual(len(parse_chengdu(self.rows)[0]), 4)

    def test_no_computed_remainder_missing_dates_or_nonresidential_substitution(self):
        for rows in [self.rows[:2], self.rows + [self.rows[1]],
            [self.rows[0], {**self.rows[1], 'dated': '2026-12-10'}, self.rows[2]],
            [self.rows[0], {**self.rows[1], 'spf_area': None}, self.rows[2]],
            [self.rows[0], {**self.rows[1], 'spf_countnum': 0}, self.rows[2]]]:
            with self.assertRaises(ValueError):
                parse_chengdu_regions(rows)

    def test_publication_acceptance_includes_regional_values_and_additivity(self):
        records = parse_chengdu(self.rows)[0] + parse_chengdu_regions(self.rows)
        date = '2026-12-11'
        series = {'estate.kvcore.estate_chengdu_transactions.' + r['metric']: {
            'unit': r['unit'], 'frequency': 'daily', 'points': {date: {**r, 'sourceUrl': PUBLIC_PAGE}}} for r in records}
        bundle = {'report': {'storage': 'kv', 'dryRun': False, 'sources': {'chengdu': {'error': None, 'releases': 1,
            'channels': {'official': {'status': 'ok', 'date': date, 'transport': 'vps_relay'}, 'regions': {'status': 'ok'}}}}},
            'shards': {'estate_chengdu_transactions:2026': {'series': series}}}
        self.assertEqual(len(published_observations(bundle)[0]), 12)
        series['estate.kvcore.estate_chengdu_transactions.central_newhome_count']['points'][date]['value'] = 2
        with self.assertRaisesRegex(ValueError, 'sum differs'):
            published_observations(bundle)


if __name__ == '__main__': unittest.main()

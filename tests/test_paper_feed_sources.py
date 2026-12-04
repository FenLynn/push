"""Public source adapters must not create new publication dates or scrape pages."""
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.paper_feed_sources import (ACTA_FEED, IRLA_FEED, IRLA_CURRENT, MAX_BODY_BYTES,
    SourceReadError, fetch_supported_feed, parse_orcid_works, parse_crossref_journal, parse_irla_current)

NOW = datetime(2026, 12, 3, 8, tzinfo=timezone.utc)
OID = '0000-0002-8995-8463'
ORCID = f'https://pub.orcid.org/v3.0/{OID}/works'
MDPI = 'https://www.mdpi.com/rss/journal/photonics'
RSS = b'<rss version="2.0"><channel><title>Journal</title><item><title>A</title><link>https://example.org/a</link><pubDate>Wed, 02 Dec 2026 00:00:00 GMT</pubDate></item></channel></rss>'


class Response:
    def __init__(self, value=b'', status=200):
        self.value = json.dumps(value).encode() if isinstance(value, dict) else value
        self.status_code = status
        self.closed = False

    def iter_content(self, size):
        for offset in range(0, len(self.value), size):
            yield self.value[offset:offset + size]

    def close(self):
        self.closed = True


def orcid_work(parts=None, *, doi='10.1000/one', put=1):
    pub = {key: {'value': str(value)} for key, value in zip(('year', 'month', 'day'), parts or [])}
    return {'work-summary': [{'visibility': 'public', 'put-code': put, 'display-index': '0',
        'title': {'title': {'value': 'Optical experiment'}}, 'publication-date': pub,
        'last-modified-date': {'value': int(NOW.timestamp() * 1000)},
        'external-ids': {'external-id': [{'external-id-type': 'doi', 'external-id-value': doi,
                                        'external-id-relationship': 'self'}]}}]}


def journal_item(parts=None):
    return {'DOI': '10.1000/one', 'ISSN': ['2304-6732'], 'title': ['Optical experiment'],
            'published-online': {'date-parts': [parts or [2026, 12, 2]]},
            'resource': {'primary': {'URL': 'https://www.mdpi.com/2304-6732/13/12/1'}},
            'author': [{'given': 'A', 'family': 'Researcher'}]}


def crossref(*items, total=None):
    return {'status': 'ok', 'message': {'items': list(items), 'total-results': len(items) if total is None else total}}


def irla_issue(date='Oct 22, 2026 1:08:25 PM'):
    return {'result': 'success', 'data': {
        'catalog': {'year': '2026', 'volume': '55', 'issue': '10', 'publishDate': date},
        'pagerFilter': {'totalrecord': 0, 'records': [
            {'journal': {'issnPpub': '1007-2276'}, 'year': '2026', 'volume': '55', 'issue': '10',
             'titleCn': 'An optical experiment', 'doi': '10.3788/IRLA20260357',
             'authors': [{'authorNameCn': 'Researcher'}], 'abstractinfoCn': '<p>Abstract</p>',
             'releaseProgress': {'lastReleaseTime': '2026-12-03 08:00'}}]}}}


class FeedSourcesTest(unittest.TestCase):
    def test_orcid_keeps_publication_date_not_record_modification(self):
        parsed = parse_orcid_works({'group': [orcid_work([2019, 3, 2])]}, OID, now=NOW)
        self.assertEqual(tuple(parsed.entries[0].published_parsed[:3]), (2019, 3, 2))
        self.assertEqual(parsed.entries[0].link, 'https://doi.org/10.1000/one')

    def test_orcid_partial_dates_are_conservative_and_explicit(self):
        parsed = parse_orcid_works({'group': [orcid_work([2026, 12])]}, OID, now=NOW)
        self.assertEqual(tuple(parsed.entries[0].published_parsed[:3]), (2026, 12, 1))
        self.assertEqual(parsed.entries[0].date_precision, 'month')

    def test_orcid_missing_and_future_dates_are_never_today(self):
        parsed = parse_orcid_works({'group': [orcid_work(), orcid_work([2027, 1, 1])]}, OID, now=NOW)
        self.assertEqual(parsed.entries, [])
        self.assertTrue(parsed.source_audit['partial'])
        self.assertEqual(parsed.source_audit['missingDates'], 1)

    def test_orcid_deduplicates_doi_group_variants(self):
        group = orcid_work([2026, 12, 1])
        parsed = parse_orcid_works({'group': [group, group]}, OID, now=NOW)
        self.assertEqual(len(parsed.entries), 1)

    def test_orcid_private_works_are_ignored(self):
        group = orcid_work([2026, 12, 1])
        group['work-summary'][0]['visibility'] = 'limited'
        self.assertEqual(parse_orcid_works({'group': [group]}, OID, now=NOW).entries, [])

    def test_orcid_malformed_response_is_not_a_successful_empty_feed(self):
        with self.assertRaises(SourceReadError):
            parse_orcid_works({'error': 'unavailable'}, OID, now=NOW)

    def test_crossref_uses_publication_not_deposit_and_rejects_foreign_issn(self):
        item = journal_item([2018, 1, 1])
        item['deposited'] = {'date-parts': [[2026, 12, 3]]}
        self.assertEqual(parse_crossref_journal(crossref(item), '2304-6732', now=NOW, retention_days=7).entries, [])
        with self.assertRaises(SourceReadError):
            parse_crossref_journal(crossref(journal_item()), '2072-666X', now=NOW, retention_days=7)

    def test_crossref_online_date_beats_future_print_date(self):
        item = journal_item()
        item['published-print'] = {'date-parts': [[2027, 1, 1]]}
        parsed = parse_crossref_journal(crossref(item), '2304-6732', now=NOW, retention_days=7)
        self.assertEqual(tuple(parsed.entries[0].published_parsed[:3]), (2026, 12, 2))
        self.assertEqual(parsed.entries[0].link, 'https://www.mdpi.com/2304-6732/13/12/1')

    def test_crossref_empty_window_is_valid_but_truncation_is_explicit(self):
        empty = parse_crossref_journal(crossref(), '2304-6732', now=NOW, retention_days=7)
        self.assertEqual(empty.entries, [])
        parsed = parse_crossref_journal(crossref(journal_item(), total=101), '2304-6732', now=NOW, retention_days=7)
        self.assertTrue(parsed.source_audit['truncated'])
        self.assertTrue(parsed.source_audit['partial'])

    def test_official_rss_is_preferred_and_redirects_are_not_followed(self):
        calls = []
        def get(url, **kwargs):
            calls.append((url, kwargs))
            return Response(RSS)
        parsed = fetch_supported_feed(MDPI, get=get, retention_days=7, now=NOW)
        self.assertEqual(parsed.source_audit['adapter'], 'publisher-rss')
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0][1]['allow_redirects'])
        self.assertNotIn('Authorization', calls[0][1]['headers'])

    def test_html_with_http_200_falls_back_only_to_fixed_crossref_journal(self):
        calls = []
        def get(url, **kwargs):
            calls.append(url)
            return Response(b'<html>Access denied</html>') if len(calls) == 1 else Response(crossref(journal_item()))
        parsed = fetch_supported_feed(MDPI, get=get, retention_days=7, now=NOW)
        self.assertEqual(calls, [MDPI, 'https://api.crossref.org/journals/2304-6732/works'])
        self.assertEqual(parsed.source_audit['adapter'], 'crossref-journal-fallback')

    def test_failed_fallback_is_not_reported_as_empty_success(self):
        with self.assertRaises(SourceReadError):
            fetch_supported_feed(MDPI, get=lambda *args, **kwargs: Response(status=403), retention_days=7, now=NOW)

    def test_orcid_response_size_is_bounded_and_connection_closed(self):
        response = Response(b'x' * (MAX_BODY_BYTES + 1))
        with self.assertRaises(SourceReadError):
            fetch_supported_feed(ORCID, get=lambda *args, **kwargs: response, retention_days=7, now=NOW)
        self.assertTrue(response.closed)

    def test_irla_channel_refresh_time_does_not_make_old_undated_articles_new(self):
        body = b'<rss version="2.0"><channel><title>IRLA</title><lastBuildDate>Thu, 03 Dec 2026 08:00:00 GMT</lastBuildDate><item><title>Undated</title><link>https://example.org/old</link></item></channel></rss>'
        parsed = fetch_supported_feed(IRLA_FEED, get=lambda *args, **kwargs: Response(body),
                                      post=lambda *args, **kwargs: Response(irla_issue()), retention_days=7, now=NOW)
        self.assertEqual(tuple(parsed.entries[0].published_parsed[:6]), (2026, 10, 22, 5, 8, 25))
        self.assertEqual(parsed.entries[0].date_precision, 'issue')
        self.assertEqual(parsed.source_audit['adapter'], 'publisher-current-issue')

    def test_irla_rss_is_preferred_when_article_dates_are_available(self):
        def reject_post(*args, **kwargs):
            self.fail('dated official RSS must not add another source request')
        parsed = fetch_supported_feed(IRLA_FEED, get=lambda *args, **kwargs: Response(RSS),
                                      post=reject_post, retention_days=7, now=NOW)
        self.assertEqual(parsed.source_audit['adapter'], 'publisher-rss')

    def test_irla_420_uses_only_the_publishers_fixed_read_query(self):
        calls = []
        def post(url, **kwargs):
            calls.append((url, kwargs))
            return Response(irla_issue())
        parsed = fetch_supported_feed(IRLA_FEED, get=lambda *args, **kwargs: Response(status=420),
                                      post=post, retention_days=7, now=NOW)
        self.assertEqual(calls[0][0], IRLA_CURRENT)
        self.assertEqual(calls[0][1]['data'], {'dataModel': 'article', 'current': '1', 'year': '', 'issue': '', 'max': '60'})
        self.assertFalse(calls[0][1]['allow_redirects'])
        self.assertNotIn('Authorization', calls[0][1]['headers'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(parsed.source_audit['primaryError'], 'HTTP 420')

    def test_irla_foreign_journal_or_issue_is_rejected(self):
        for key, value in [('journal', {'issnPpub': '1000-3290'}), ('issue', '11')]:
            data = irla_issue()
            data['data']['pagerFilter']['records'][0][key] = value
            with self.assertRaises(SourceReadError):
                parse_irla_current(data, now=NOW)

    def test_irla_missing_date_never_falls_back_to_release_or_fetch_time(self):
        for stamp in ['', 'not a date', 'Jan 01, 2027 1:00:00 PM']:
            with self.assertRaises(SourceReadError):
                parse_irla_current(irla_issue(stamp), now=NOW)

    def test_irla_does_not_treat_failed_api_as_successful_empty_issue(self):
        for result in ({'result': 'failure', 'data': {}}, {'result': 'success', 'data': {}}):
            with self.assertRaises(SourceReadError):
                parse_irla_current(result, now=NOW)

    def test_irla_new_year_issue_uses_publisher_timezone_for_year_validation(self):
        data = irla_issue('Jan 1, 2026 12:00:00 AM')
        data['data']['catalog']['issue'] = '1'
        data['data']['pagerFilter']['records'][0]['issue'] = '1'
        parsed = parse_irla_current(data, now=NOW)
        self.assertEqual(tuple(parsed.entries[0].published_parsed[:6]), (2025, 12, 31, 16, 0, 0))

    def test_irla_item_bound_and_truncation_are_explicit(self):
        data = irla_issue()
        data['data']['pagerFilter']['totalrecord'] = 100
        self.assertTrue(parse_irla_current(data, now=NOW).source_audit['truncated'])
        data['data']['pagerFilter']['records'] *= 61
        with self.assertRaises(SourceReadError):
            parse_irla_current(data, now=NOW)

    def test_acta_errors_remain_errors_without_silently_using_year_only_records(self):
        with self.assertRaises(SourceReadError):
            fetch_supported_feed(ACTA_FEED, get=lambda *args, **kwargs: Response(status=403), retention_days=7, now=NOW)

    def test_other_sources_and_lookalike_hosts_remain_unchanged(self):
        def reject(*args, **kwargs):
            self.fail('unconfigured source was fetched by adapter')
        for url in ('https://www.nature.com/nature.rss', ORCID + '?token=x', ORCID.replace('pub.orcid.org', 'example.org')):
            self.assertIsNone(fetch_supported_feed(url, get=reject, retention_days=7, now=NOW))


if __name__ == '__main__':
    unittest.main()

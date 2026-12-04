"""Verify source changes preserve ingestion and the legacy paper fallback."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import scripts.fetch_to_d1 as ingest
from sources.paper.source import PaperSource
from core.paper_feed_sources import parse_orcid_works
from tests.test_paper_feed_sources import NOW, OID, ORCID, IRLA_FEED, Response, orcid_work, irla_issue


def test_old_orcid_works_never_reach_database():
    parsed = parse_orcid_works({'group': [orcid_work([2018, 5])]}, OID, now=NOW)
    def reject_write(*args, **kwargs):
        raise AssertionError('Old work reached D1')
    with patch.object(ingest, 'fetch_feed', return_value=parsed):
        result = ingest.process_feed_and_insert({'title': 'researcher', 'url': ORCID}, SimpleNamespace(query=reject_write))
    assert result['skipped_old'] == 1
    assert result['inserted'] == 0
    assert result['fetch_failed'] is False


def test_adapter_error_remains_a_feed_failure_without_database_access():
    with patch('core.paper_feed_sources.requests.get', return_value=Response(status=403)):
        parsed = ingest.fetch_feed(ORCID)
    assert parsed.source_error == 'HTTP 403'
    with patch.object(ingest, 'fetch_feed', return_value=parsed):
        result = ingest.process_feed_and_insert({'title': 'researcher', 'url': ORCID}, None)
    assert result['fetch_failed'] is True
    assert result['source_error'] == 'HTTP 403'


def test_structured_metadata_does_not_trigger_article_scraping():
    entry = parse_orcid_works({'group': [orcid_work([2026, 12, 2])]}, OID, now=NOW).entries[0]
    with patch.object(ingest, 'fetch_article_metadata', side_effect=AssertionError('Unexpected article request')):
        content = ingest.build_entry_content(entry, entry.link)
    assert content['doi'] == '10.1000/ONE'
    assert 'orcid' in content['metadata_source']
    assert content['authors'] == ''


def test_direct_paper_fallback_accepts_orcid_json_and_keeps_original_date():
    source = PaperSource.__new__(PaperSource)
    with patch('core.paper_feed_sources.requests.get', return_value=Response({'group': [orcid_work([2018, 5, 3])]})):
        result = source._fetch_feed({'title': 'researcher', 'url': ORCID, 'type': 'researcher'})
    assert result['articles'][0]['datetime'] == datetime(2018, 5, 3)
    assert result['type'] == 'researcher'


def test_undated_official_feed_uses_issue_date_and_does_not_import_old_articles():
    body = b'<rss version="2.0"><channel><title>IRLA</title><item><title>A</title><link>https://example.org/a</link></item></channel></rss>'
    with patch('core.paper_feed_sources.requests.get', return_value=Response(body)), \
         patch('core.paper_feed_sources.requests.post', return_value=Response(irla_issue())):
        parsed = ingest.fetch_feed(IRLA_FEED)
    with patch.object(ingest, 'fetch_feed', return_value=parsed):
        result = ingest.process_feed_and_insert({'title': 'irla', 'url': IRLA_FEED}, None)
    assert result['inserted'] == 0
    assert result['skipped_old'] == 1
    assert result['source']['adapter'] == 'publisher-current-issue'
    assert result['latest_entry_date_source'] == 'publisher_issue'


def test_irla_structured_metadata_needs_no_article_page_requests():
    from core.paper_feed_sources import parse_irla_current
    entry = parse_irla_current(irla_issue(), now=NOW).entries[0]
    with patch.object(ingest, 'fetch_article_metadata', side_effect=AssertionError('Unexpected page read')):
        content = ingest.build_entry_content(entry, entry.link)
    assert content['doi'] == '10.3788/IRLA20260357'
    assert content['volume'] == '55'
    assert content['issue'] == '10'
    assert 'publisher-current-issue' in content['metadata_source']


def test_irla_direct_paper_fallback_shares_read_adapter_and_keeps_issue_date():
    source = PaperSource.__new__(PaperSource)
    with patch('core.paper_feed_sources.requests.get', return_value=Response(status=420)), \
         patch('core.paper_feed_sources.requests.post', return_value=Response(irla_issue())):
        result = source._fetch_feed({'title': 'irla', 'url': IRLA_FEED, 'type': 'journal'})
    assert result['articles'][0]['datetime'] == datetime(2026, 10, 22, 5, 8, 25)

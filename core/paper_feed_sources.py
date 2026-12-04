"""Anonymous, bounded source adapters for the explicitly configured paper feeds.

These functions fetch public metadata only. They never ingest, send, or cache data.
"""
from datetime import datetime, timedelta, timezone
import json
import re
from urllib.parse import urlsplit

import feedparser
import requests

USER_AGENT = 'Push-PaperFeeds/1.0 (+https://github.com/FenLynn/push)'
MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_CROSSREF_ITEMS = 100
MAX_IRLA_ITEMS = 60
ORCID_URL = re.compile(r'https://pub\.orcid\.org/v3\.0/(\d{4}-\d{4}-\d{4}-\d{3}[\dX])/works')
JOURNAL_FALLBACKS = {
    'https://www.mdpi.com/rss/journal/micromachines': '2072-666X',
    'https://www.mdpi.com/rss/journal/photonics': '2304-6732',
}
IRLA_FEED = 'https://www.spacejournal.cn/hwyjggc/rss/current.xml'
IRLA_CURRENT = 'https://www.spacejournal.cn/hwyjggc/data/tplData'
ACTA_FEED = 'https://wulixb.iphy.ac.cn/rss/current.xml'


class SourceReadError(ValueError):
    pass


def _body(url, *, get, accept, params=None):
    # No credentials, redirects, pagination, article-page scraping or retries.
    response = get(url, params=params, headers={'User-Agent': USER_AGENT, 'Accept': accept},
                   timeout=(5, 20), allow_redirects=False, stream=True)
    return _response_body(response)


def _response_body(response):
    try:
        if response.status_code != 200:
            raise SourceReadError(f'HTTP {response.status_code}')
        chunks, size = [], 0
        for chunk in response.iter_content(16384):
            size += len(chunk)
            if size > MAX_BODY_BYTES:
                raise SourceReadError('source response exceeds 4 MiB')
            chunks.append(chunk)
        return b''.join(chunks)
    finally:
        response.close()


def _json(body):
    try:
        value = json.loads(body)
    except (ValueError, UnicodeError) as error:
        raise SourceReadError('invalid metadata JSON') from error
    if not isinstance(value, dict):
        raise SourceReadError('invalid metadata object')
    return value


def _date(parts):
    """Use the lower bound of a stated year/month; never invent today's date."""
    try:
        if not isinstance(parts, list) or not 1 <= len(parts) <= 3:
            return None
        return datetime(*[int(value) for value in parts], *([1] * (3 - len(parts))), tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _entry(title, link, date, *, precision, metadata_source, **fields):
    if not title or not date or urlsplit(link).scheme not in {'http', 'https'}:
        return None
    return feedparser.FeedParserDict(title=title, link=link, id=link,
        published=date.isoformat(), published_parsed=date.utctimetuple(),
        date_precision=precision, metadata_source=metadata_source, **fields)


def _feed(entries, source, **details):
    entries.sort(key=lambda entry: entry.published, reverse=True)
    return feedparser.FeedParserDict(entries=entries, feed={'title': source},
        source_audit={'adapter': source, **details})


def parse_orcid_works(data, orcid, *, now=None):
    now = now or datetime.now(timezone.utc)
    groups = data.get('group')
    if not isinstance(groups, list) or len(groups) > 2000:
        raise SourceReadError('invalid ORCID works structure')
    entries, seen, missing_dates = [], set(), 0
    for group in groups:
        summaries = group.get('work-summary') if isinstance(group, dict) else None
        if not isinstance(summaries, list) or not summaries:
            raise SourceReadError('invalid ORCID work summary')
        # display-index is ORCID's preferred representation within this work group.
        summary = max(summaries, key=lambda item: int(item.get('display-index') or 0))
        if summary.get('visibility') != 'public':
            continue
        pub = summary.get('publication-date') or {}
        parts = []
        for key in ('year', 'month', 'day'):
            value = (pub.get(key) or {}).get('value')
            if value is None:
                break
            parts.append(value)
        date = _date(parts)
        if not date:
            missing_dates += 1
            continue
        if date > now:
            continue
        ids = (summary.get('external-ids') or {}).get('external-id', [])
        doi = next((str(item.get('external-id-value') or '').strip() for item in ids
                    if item.get('external-id-type') == 'doi' and item.get('external-id-relationship') == 'self'), '')
        doi = doi.removeprefix('https://doi.org/').removeprefix('http://doi.org/')
        if doi and not re.fullmatch(r'10\.\d{4,9}/\S+', doi, re.I):
            doi = ''
        link = f'https://doi.org/{doi}' if doi else (summary.get('url') or {}).get('value') or ''
        if not link and isinstance(summary.get('put-code'), int):
            link = f'https://orcid.org/{orcid}/work/{summary["put-code"]}'
        title = str(((summary.get('title') or {}).get('title') or {}).get('value') or '').strip()
        precision = ('year', 'month', 'day')[len(parts) - 1]
        entry = _entry(title, link, date, precision=precision, metadata_source='orcid', doi=doi)
        if entry and link.lower() not in seen:
            entries.append(entry)
            seen.add(link.lower())
    return _feed(entries, 'orcid-public', works=len(groups), missingDates=missing_dates,
                 partial=missing_dates > 0, datePolicy='partial dates use the start of the stated year/month; missing dates are excluded')


def parse_crossref_journal(data, issn, *, now, retention_days):
    message = data.get('message')
    if data.get('status') != 'ok' or not isinstance(message, dict) or not isinstance(message.get('items'), list):
        raise SourceReadError('invalid Crossref journal response')
    items, total = message['items'], message.get('total-results')
    if not isinstance(total, int) or total < 0 or len(items) > MAX_CROSSREF_ITEMS or (total and not items):
        raise SourceReadError('invalid Crossref journal count')
    entries, seen, missing_dates = [], set(), 0
    for item in items:
        if not isinstance(item, dict) or issn not in item.get('ISSN', []):
            raise SourceReadError('Crossref returned a different journal ISSN')
        title = (item.get('title') or [''])[0]
        doi = str(item.get('DOI') or '').strip()
        if not title or not re.fullmatch(r'10\.\d{4,9}/\S+', doi, re.I):
            raise SourceReadError('Crossref article missing title or DOI')
        dates = []
        for key in ('published-online', 'published-print', 'published', 'issued'):
            parts = (item.get(key) or {}).get('date-parts', [[]])[0]
            date = _date(parts)
            if date:
                dates.append((date, len(parts)))
        if not dates:
            missing_dates += 1
            continue
        date, precision = min(dates)
        # created/deposited/indexed timestamps are never publication dates.
        if not now - timedelta(days=retention_days) <= date <= now:
            continue
        link = ((item.get('resource') or {}).get('primary') or {}).get('URL') or f'https://doi.org/{doi}'
        authors = [{'name': ' '.join(filter(None, [author.get('given'), author.get('family')]))}
                   for author in item.get('author', [])]
        entry = _entry(str(title), link, date, precision=('year', 'month', 'day')[precision - 1],
            metadata_source='crossref-journal', doi=doi, authors=authors,
            summary=item.get('abstract') or '', volume=str(item.get('volume') or ''),
            issue=str(item.get('issue') or ''), pages=str(item.get('page') or ''))
        if entry and doi.lower() not in seen:
            entries.append(entry)
            seen.add(doi.lower())
    return _feed(entries, 'crossref-journal-fallback', issn=issn, total=total,
                 returned=len(items), truncated=total > len(items), missingDates=missing_dates,
                 partial=total > len(items) or missing_dates > 0)


def _rss(body):
    parsed = feedparser.parse(body)
    if not parsed.get('version') or (parsed.bozo and not parsed.entries):
        raise SourceReadError('response is not RSS/Atom')
    return parsed


def _irla_issue_date(value):
    # The public catalogue is in Asia/Shanghai. Its timestamp has been checked
    # against the same issue's epoch-millisecond value on the publisher homepage.
    match = re.fullmatch(r'([A-Z][a-z]{2}) (\d{1,2}), (\d{4}) (\d{1,2}):(\d{2}):(\d{2}) (AM|PM)', str(value or ''))
    if not match:
        raise SourceReadError('publisher issue publication date unavailable')
    month, day, year, hour, minute, second, half = match.groups()
    months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
    try:
        if not 1 <= int(hour) <= 12:
            raise ValueError('invalid hour')
        return datetime(int(year), months.index(month) + 1, int(day),
                        int(hour) % 12 + (12 if half == 'PM' else 0), int(minute), int(second),
                        tzinfo=timezone(timedelta(hours=8))).astimezone(timezone.utc)
    except ValueError as error:
        raise SourceReadError('invalid publisher issue publication date') from error


def parse_irla_current(data, *, now):
    payload = data.get('data')
    if data.get('result') != 'success' or not isinstance(payload, dict):
        raise SourceReadError('publisher current-issue response unavailable')
    catalog, pager = payload.get('catalog'), payload.get('pagerFilter')
    if not isinstance(catalog, dict) or not isinstance(pager, dict) or not isinstance(pager.get('records'), list):
        raise SourceReadError('invalid publisher current-issue structure')
    records = pager['records']
    if len(records) > MAX_IRLA_ITEMS:
        raise SourceReadError('publisher current-issue sample exceeds bound')
    year, volume, issue = (str(catalog.get(key) or '') for key in ('year', 'volume', 'issue'))
    if not all(re.fullmatch(r'\d{1,4}', value) for value in (year, volume, issue)):
        raise SourceReadError('publisher issue identifiers unavailable')
    publication = _irla_issue_date(catalog.get('publishDate'))
    if publication.astimezone(timezone(timedelta(hours=8))).year != int(year) or publication > now:
        raise SourceReadError('publisher issue publication date inconsistent')
    entries, seen = [], set()
    for item in records:
        journal = item.get('journal') if isinstance(item, dict) else None
        if not isinstance(journal, dict) or '1007-2276' not in {journal.get('issnPpub'), journal.get('issnEpub')}:
            raise SourceReadError('publisher returned a different journal ISSN')
        if any(str(item.get(key) or '') != value for key, value in [('year', year), ('volume', volume), ('issue', issue)]):
            raise SourceReadError('publisher article and issue identifiers differ')
        doi = str(item.get('doi') or '').strip()
        title = str(item.get('titleCn') or item.get('titleEn') or '').strip()
        if not title or not re.fullmatch(r'10\.3788/IRLA[A-Z0-9._-]+', doi, re.I):
            raise SourceReadError('publisher article title or DOI unavailable')
        authors = [{'name': str(author.get('authorNameCn') or author.get('authorNameEn') or '').strip()}
                   for author in item.get('authors', [])]
        link = f'https://www.spacejournal.cn/hwyjggc/article/doi/{doi}'
        entry = _entry(title, link, publication, precision='issue', metadata_source='publisher-current-issue',
                       doi=doi, authors=authors, summary=item.get('abstractinfoCn') or item.get('abstractinfoEn') or '',
                       volume=volume, issue=issue, pages=str(item.get('page') or ''))
        if entry and doi.lower() not in seen:
            entries.append(entry)
            seen.add(doi.lower())
    total = pager.get('totalrecord')
    truncated = len(records) >= MAX_IRLA_ITEMS or (isinstance(total, int) and total > len(records))
    return _feed(entries, 'publisher-current-issue', year=year, volume=volume, issue=issue,
                 issuePublishedAt=publication.isoformat(), returned=len(records), limit=MAX_IRLA_ITEMS,
                 truncated=truncated, partial=truncated, scope='current issue; no early-access or archive pagination',
                 datePolicy='publisher catalogue publication date; issue-level precision, never fetch or article-modification time')


def _irla_current(post, now):
    # Exact public read query used by getIssueArticleList in the publisher's
    # /style/js/init.js. No authentication, URL passthrough or write operation.
    response = post(IRLA_CURRENT, data={'dataModel': 'article', 'current': '1', 'year': '', 'issue': '', 'max': str(MAX_IRLA_ITEMS)},
                    headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'},
                    timeout=(5, 20), allow_redirects=False, stream=True)
    return parse_irla_current(_json(_response_body(response)), now=now)


def fetch_supported_feed(url, *, retention_days, get=None, post=None, now=None):
    """None means this source belongs to the unchanged legacy feed loader."""
    get, now = get or requests.get, now or datetime.now(timezone.utc)
    if match := ORCID_URL.fullmatch(url):
        return parse_orcid_works(_json(_body(url, get=get, accept='application/json')), match[1], now=now)
    if url == IRLA_FEED:
        try:
            parsed = _rss(_body(url, get=get, accept='application/rss+xml, application/xml'))
            missing = sum(not (entry.get('published_parsed') or entry.get('updated_parsed')) for entry in parsed.entries)
            if not missing:
                parsed['source_audit'] = {'adapter': 'publisher-rss'}
                return parsed
            primary_error = f'{missing} RSS articles missing publication date'
        except (requests.RequestException, SourceReadError) as error:
            primary_error = str(error)[:120]
        parsed = _irla_current(post or requests.post, now)
        parsed.source_audit['primaryError'] = primary_error
        return parsed
    if url == ACTA_FEED:
        parsed = _rss(_body(url, get=get, accept='application/rss+xml, application/xml'))
        parsed['source_audit'] = {'adapter': 'publisher-rss'}
        return parsed
    if issn := JOURNAL_FALLBACKS.get(url):
        try:
            parsed = _rss(_body(url, get=get, accept='application/rss+xml, application/xml'))
            parsed['source_audit'] = {'adapter': 'publisher-rss'}
            return parsed
        except (requests.RequestException, SourceReadError) as error:
            primary_error = str(error)[:120]
        # Only these two fixed journals can use the already integrated Crossref API.
        params = {'filter': f'from-pub-date:{(now - timedelta(days=retention_days)).date()},until-pub-date:{now.date()},type:journal-article',
                  'sort': 'published', 'order': 'desc', 'rows': MAX_CROSSREF_ITEMS}
        data = _json(_body(f'https://api.crossref.org/journals/{issn}/works', get=get,
                           accept='application/json', params=params))
        parsed = parse_crossref_journal(data, issn, now=now, retention_days=retention_days)
        parsed.source_audit['primaryError'] = primary_error
        return parsed
    return None

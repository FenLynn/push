"""Stream IMDb's official daily ratings, retaining only requested title IDs."""
import gzip
import io
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import monotonic
import requests
from .netflix import age_hours

DATASET = 'https://datasets.imdbws.com/title.ratings.tsv.gz'


def read_ratings(stream, wanted):
    if stream.readline(200).strip() != 'tconst\taverageRating\tnumVotes':
        raise ValueError('Unexpected IMDb schema')
    found = {}; size = 0
    for line in stream:
        size += len(line)
        if size > 100_000_000: raise ValueError('IMDb expanded data exceeded budget')
        parts = line.rstrip('\r\n').split('\t')
        if len(parts) != 3 or parts[0] not in wanted: continue
        value = float(parts[1]); votes = int(parts[2])
        if 0 < value <= 10 and votes > 0:
            found[parts[0]] = {'value':value,'votes':votes}
    return found


class BoundedReader:
    def __init__(self, raw):
        self.raw = raw; self.size = 0; self.deadline = monotonic() + 40

    def read(self, size=-1):
        if monotonic() > self.deadline: raise ValueError('IMDb time budget exhausted')
        data = self.raw.read(min(size if size >= 0 else 65536, 65536))
        self.size += len(data)
        if self.size > 16_000_000: raise ValueError('IMDb download exceeded budget')
        return data


def fetch_ratings(wanted, old):
    headers = {'User-Agent':'SciDashboard/1.0 personal life briefing'}
    if old.get('etag') and all(sid in (old.get('entries') or {}) for sid in wanted):
        headers['If-None-Match'] = old['etag']
    with requests.get(DATASET, headers=headers, stream=True, timeout=(7,12)) as response:
        if response.status_code == 304: return None
        response.raise_for_status()
        if int(response.headers.get('Content-Length') or 0) > 16_000_000: raise ValueError('IMDb dataset too large')
        with gzip.GzipFile(fileobj=BoundedReader(response.raw)) as zipped:
            with io.TextIOWrapper(zipped, encoding='utf-8') as text:
                entries = read_ratings(text, wanted)
        modified = response.headers.get('Last-Modified')
        date = parsedate_to_datetime(modified).date().isoformat() if modified else ''
        return {'entries':entries,'etag':response.headers.get('ETag',''),'dataDate':date}


def collect_imdb(wanted, previous, *, fetcher=fetch_ratings, now=None):
    now = now or datetime.now(timezone.utc); stamp = now.isoformat(timespec='seconds')
    wanted = {sid for sid in wanted if re.fullmatch(r'tt\d{7,10}', str(sid))}
    wanted = set(sorted(wanted)[:200]); old = previous.get('imdbRatings') or {}
    if not wanted: return old
    if age_hours(old.get('checkedAt'),now)<20: return old
    try:
        result = fetcher(wanted,old)
        if result is None: return {**old,'checkedAt':stamp,'state':'fresh'}
        return {**result,'updatedAt':stamp,'checkedAt':stamp,'state':'fresh','sourceUrl':'https://data.imdb.com/non-commercial-datasets/'}
    except (requests.RequestException,ValueError,TypeError,OSError,EOFError):
        valid = age_hours(old.get('updatedAt'),now)<7*24
        return {**old,'entries':old.get('entries',{}) if valid else {},'checkedAt':stamp,'state':'cached' if valid else 'unavailable'}

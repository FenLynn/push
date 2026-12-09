"""Push-owned ABC tag records and additive optics snapshot annotations.

Keywords remain untouched. This module neither calls a model nor sends messages.
"""
import copy
import hashlib
import json
from datetime import datetime, timezone

from core.paper_review import ReviewStore, VERSION, validate


def utc_stamp(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Review timestamp must include a timezone')
    return parsed.astimezone(timezone.utc).isoformat()


def paper_key(item):
    doi = str(item.get('doi') or '').strip().lower()
    for prefix in ('https://doi.org/', 'http://doi.org/', 'doi:'):
        if doi.startswith(prefix):
            doi = doi[len(prefix):].strip()
            break
    return 'doi:' + doi if doi.startswith('10.') and '/' in doi else 'push:' + item['id']


class PaperLabelStore(ReviewStore):
    def ensure(self):
        # Independent of the short-lived RSS rows. Original attempts retain history.
        self.rows('''CREATE TABLE IF NOT EXISTS paper_abc_labels (
            article_id TEXT PRIMARY KEY, paper_key TEXT NOT NULL,
            evidence_fingerprint TEXT NOT NULL, reviewed_at TEXT NOT NULL,
            label_json TEXT NOT NULL)''')
        self.rows('CREATE INDEX IF NOT EXISTS idx_paper_abc_identity ON paper_abc_labels(paper_key)')
        self.rows('''CREATE TABLE IF NOT EXISTS paper_abc_sync (
            batch_id TEXT PRIMARY KEY, source_updated_at TEXT NOT NULL)''')

    def sync_completed(self):
        """Materialize validated completed attempts without re-calling Gemini.

        This also repairs a crash between completing a paid attempt and saving its
        tags. One atomic bulk query per 100 records; identical rows are not written.
        """
        self.ensure()
        exists = self.rows("SELECT name FROM sqlite_master WHERE type='table' AND name='paper_review_batches'")
        if not exists:
            return 0
        pending = []
        synced = []
        for batch in self.rows('''SELECT b.batch_id,b.input_json,b.output_json,b.updated_at
            FROM paper_review_batches b LEFT JOIN paper_abc_sync s ON b.batch_id=s.batch_id
            WHERE b.status='completed' AND (s.batch_id IS NULL OR s.source_updated_at!=b.updated_at)
            ORDER BY datetime(b.updated_at),b.batch_id'''):
            items = json.loads(batch['input_json'])
            reviews = validate({'reviews': json.loads(batch['output_json'])}, items)
            by_id = {item['id']: item for item in items}
            reviewed_at = utc_stamp(batch['updated_at'])
            for review in reviews:
                item = by_id[review['id']]
                grade = review['proposedGrade'] if review['status'] == 'candidate' else None
                label = {'status': review['status'], 'grade': grade, 'tags': [grade] if grade else [],
                         'reason': review['reason'], 'summary': review['summary'], 'missing': review['missing'],
                         'evidenceScope': item['evidenceScope'], 'evidenceFingerprint': item['fingerprint'],
                         'policyVersion': VERSION, 'model': review.get('model'), 'reviewedAt': reviewed_at,
                         'title': item['title'], 'doi': item.get('doi'), 'url': item.get('url')}
                pending.append({'articleId': item['id'], 'paperKey': paper_key(item),
                                'fingerprint': item['fingerprint'], 'reviewedAt': reviewed_at,
                                'labelJson': json.dumps(label, ensure_ascii=False, sort_keys=True)})
            synced.append({'batchId': batch['batch_id'], 'updatedAt': batch['updated_at']})
        changed = 0
        for offset in range(0, len(pending), 100):
            updated = self.rows('''INSERT INTO paper_abc_labels
                (article_id,paper_key,evidence_fingerprint,reviewed_at,label_json)
                SELECT json_extract(value,'$.articleId'),json_extract(value,'$.paperKey'),
                    json_extract(value,'$.fingerprint'),json_extract(value,'$.reviewedAt'),
                    json_extract(value,'$.labelJson') FROM json_each(?) WHERE 1
                ON CONFLICT(article_id) DO UPDATE SET paper_key=excluded.paper_key,
                    evidence_fingerprint=excluded.evidence_fingerprint,
                    reviewed_at=excluded.reviewed_at,label_json=excluded.label_json
                WHERE excluded.reviewed_at>=paper_abc_labels.reviewed_at
                    AND excluded.label_json!=paper_abc_labels.label_json RETURNING article_id''',
                [json.dumps(pending[offset:offset + 100], ensure_ascii=False)])
            changed += len(updated)
        # Only mark AFTER all tag writes. A crash/failure is repaired without AI.
        if synced:
            self.rows('''INSERT INTO paper_abc_sync(batch_id,source_updated_at)
                SELECT json_extract(value,'$.batchId'),json_extract(value,'$.updatedAt')
                FROM json_each(?) WHERE 1 ON CONFLICT(batch_id) DO UPDATE
                SET source_updated_at=excluded.source_updated_at''', [json.dumps(synced)])
        return changed

    def labels(self, article_ids=None):
        # Snapshot reads never create tables or change a paid reservation.
        if not self.rows("SELECT name FROM sqlite_master WHERE type='table' AND name='paper_abc_labels'"):
            return {}, 'not_initialized'
        labels = {}
        sql = 'SELECT article_id,label_json FROM paper_abc_labels'
        params = []
        if article_ids is not None:
            sql += ' WHERE article_id IN (SELECT value FROM json_each(?))'
            params = [json.dumps(article_ids)]
        for row in self.rows(sql, params):
            label = json.loads(row['label_json'])
            if (not isinstance(label, dict) or label.get('status') not in ('candidate', 'exclude', 'pending')
                    or not isinstance(label.get('evidenceFingerprint'), str)
                    or not label['evidenceFingerprint']):
                raise RuntimeError('Invalid ABC tag record; do not publish guessed labels')
            grade = label.get('grade')
            if ((label['status'] == 'candidate' and grade not in ('A', 'B', 'C'))
                    or (label['status'] != 'candidate' and grade is not None)
                    or label.get('tags') != ([grade] if grade else [])):
                raise RuntimeError('Invalid ABC grade/status; leave existing data untouched')
            labels[row['article_id']] = label
        return labels, 'available'


def annotate_items(items, labels, availability='available'):
    """Add ABC metadata only when the current input fingerprint was reviewed."""
    for item in items:
        label = labels.get(item['id'])
        fingerprint = item.get('reviewFingerprint')
        matched = bool(fingerprint and label and label['evidenceFingerprint'] == fingerprint)
        if matched:
            # Title/DOI/URL already belong to the article, not its tag attributes.
            item['abcReview'] = {key: value for key, value in label.items() if key not in ('title', 'doi', 'url')}
            item['abcGrade'] = label['grade']
            item['abcTags'] = list(label['tags'])
        else:
            status = 'stale' if label else 'unreviewed'
            if availability not in ('available', 'not_initialized'):
                status = 'unavailable'
            item.update({'abcGrade': None, 'abcTags': [], 'abcReview': {'status': status}})
    return items


def refresh_snapshot(snapshot, labels, availability='available'):
    result = copy.deepcopy(snapshot)
    annotate_items(result['items'], labels, availability)
    meta = result.setdefault('meta', {})
    meta['abcLabels'] = {'status': availability, 'policyVersion': VERSION,
                         'tagged': sum(bool(item['abcTags']) for item in result['items']),
                         'reviewed': sum(item['abcReview']['status'] in ('candidate', 'exclude', 'pending') for item in result['items']),
                         'updatedAt': datetime.now(timezone.utc).isoformat()}
    meta.pop('etag', None)
    text = json.dumps(result, ensure_ascii=False, separators=(',', ':'))
    meta['etag'] = hashlib.md5(text.encode('utf-8')).hexdigest()
    return result

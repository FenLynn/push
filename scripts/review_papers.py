"""Assign Push ABC tags to retained finalized papers without changing keywords."""
import argparse
import json
import os
import re
from pathlib import Path
import sys
import time
import uuid
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.paper_review import (BJT, POLICY, ReviewStore, prepare, batches, validate,
                              response_json, DAILY_REQUEST_HARD_LIMIT,
                              MINUTE_REQUEST_HARD_LIMIT, REQUEST_SPACING_SECONDS, ROLLING_QUOTA_HOURS)
from core.paper_labels import PaperLabelStore


class GeminiHTTPError(RuntimeError):
    def __init__(self, response, api_key):
        # Keep diagnostics small and scrub credentials even if a provider echoes them.
        # Never print raw response bodies, headers, prompts or model inputs.
        self.receipt = {'httpStatus': response.status_code}
        try:
            error = response.json().get('error', {})
            if isinstance(error, dict):
                status = error.get('status')
                if isinstance(status, str) and re.fullmatch(r'[A-Z_]{1,50}', status):
                    self.receipt['providerStatus'] = status
                message = error.get('message')
                if isinstance(message, str):
                    message = message.replace(api_key, '[REDACTED]')
                    message = re.sub(r'AIza[A-Za-z0-9_-]+', '[REDACTED]', message)
                    message = re.sub(r'https?://\S+', '[URL]', message)
                    self.receipt['providerMessage'] = ' '.join(message.split())[:300]
        except (ValueError, AttributeError, TypeError):
            pass
        super().__init__('Gemini review HTTP ' + str(response.status_code) + '; no automatic retry')


def review_settings():
    """Review-specific Gemini settings; don't turn on or modify Paper summaries."""
    model = os.getenv('PAPER_REVIEW_MODEL') or os.getenv('GEMINI_MODEL') or 'gemini-3.8-flash'
    # Note's config is a comma-separated fallback list; deliberately use only first.
    model = re.split(r'[,\n]', model)[0].strip()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', model):
        raise RuntimeError('Invalid Gemini model id')
    key = os.getenv('GEMINI_API_KEY', '').strip()
    if not key or key.startswith('#'):
        raise RuntimeError('GEMINI_API_KEY missing in this runtime; no model request attempted')
    return {'provider': 'gemini', 'api_key': key, 'model': model}


def gemini_call(items, settings):
    import requests
    schema = {'type': 'OBJECT', 'properties': {'reviews': {'type': 'ARRAY', 'items': {
        'type': 'OBJECT', 'properties': {
            'id': {'type': 'STRING'},
            'status': {'type': 'STRING', 'enum': ['candidate', 'exclude', 'pending']},
            'proposedGrade': {'type': 'STRING', 'nullable': True, 'enum': ['A', 'B', 'C']},
            'reason': {'type': 'STRING'}, 'summary': {'type': 'STRING'},
            'missing': {'type': 'ARRAY', 'items': {'type': 'STRING'}}},
        'required': ['id', 'status', 'proposedGrade', 'reason', 'summary', 'missing']}}},
        'required': ['reviews']}
    payload = {'systemInstruction': {'parts': [{'text': POLICY}]},
        'contents': [{'role': 'user', 'parts': [{'text': json.dumps({'papers': items}, ensure_ascii=False)}]}],
        'generationConfig': {'maxOutputTokens': 32768,
                             'thinkingConfig': {'thinkingLevel': 'LOW'},
                             'responseMimeType': 'application/json', 'responseSchema': schema}}
    url = 'https://generativelanguage.googleapis.com/v1beta/models/' + settings['model'] + ':generateContent'
    try:
        # Redirects could make more HTTP requests than the reserved one.
        response = requests.post(url, json=payload, headers={
            'x-goog-api-key': settings['api_key'], 'Content-Type': 'application/json'}, timeout=(10, 240),
            allow_redirects=False)
        if response.status_code != 200:
            raise GeminiHTTPError(response, settings['api_key'])
        result = response.json()
        candidate = result['candidates'][0]
        if candidate.get('finishReason') != 'STOP':
            raise RuntimeError('Gemini output incomplete or blocked; no automatic paid retry')
        text = ''.join(p.get('text', '') for p in candidate['content']['parts'] if not p.get('thought'))
        reviews = validate(response_json(text), items)
        return reviews, {'provider': 'gemini', 'model': settings['model'],
                         'usage': result.get('usageMetadata'), 'requestId': result.get('responseId')}
    except (requests.RequestException, KeyError, ValueError, IndexError, TypeError):
        raise RuntimeError('Gemini request/response uncertain; no automatic paid retry') from None


def model_call(items, settings):
    if settings.get('provider') != 'gemini':
        raise RuntimeError('Paper batch review uses the explicitly selected Gemini provider only')
    return gemini_call(items, settings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from-file', type=Path)
    parser.add_argument('--output', type=Path, default=Path('output/paper/review/latest.json'))
    parser.add_argument('--execute', action='store_true', help='Enable real model calls and durable review checkpoints')
    parser.add_argument('--batch-size', type=int, default=40)
    parser.add_argument('--max-calls', type=int, default=2, help='Per-run request limit; the shared daily hard cap is independent')
    parser.add_argument('--sync-only', action='store_true', help='Materialize prior paid results as tags without calling Gemini')
    parser.add_argument('--no-dotenv', action='store_true', help='Use only explicitly supplied runtime credentials')
    parser.add_argument('--pilot-limit', type=int, help='Explicit pilot only; never a production per-journal cap')
    parser.add_argument('--since', default=os.getenv('PAPER_REVIEW_SINCE', '2026-12-09'), help='First-seen lower bound for Push tagging rollout')
    args = parser.parse_args()
    if not 1 <= args.max_calls <= DAILY_REQUEST_HARD_LIMIT or (args.pilot_limit is not None and args.pilot_limit < 1):
        parser.error('Invalid call budget or pilot limit')
    if args.execute and args.sync_only:
        parser.error('--execute and --sync-only are mutually exclusive')
    from dotenv import load_dotenv
    if not args.no_dotenv:
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    if args.sync_only:
        from core.d1_client import D1Client
        updated = PaperLabelStore(D1Client().query).sync_completed()
        print(json.dumps({'scope': 'push_abc_labels', 'labelsUpdated': updated, 'apiAttempts': 0}))
        return 0
    now = datetime.now(BJT)
    day = now.date().isoformat()
    store = None
    if args.from_file:
        rows = json.loads(args.from_file.read_text(encoding='utf-8'))
    else:
        from core.d1_client import D1Client
        store = ReviewStore(D1Client().query)
        # All retained dates, no keyword/per-journal filters or LIMIT: catches after-18:00
        # arrivals and prior missed runs while the source retains them (~7 days).
        datetime.strptime(args.since, '%Y-%m-%d')
        rows = store.rows("SELECT * FROM articles WHERE COALESCE(ingest_finalized_at,'')!='' AND datetime(COALESCE(NULLIF(first_seen_at,''),created_at))>=datetime(?) AND datetime(created_at)<=datetime(?) ORDER BY created_at,id", [args.since, now.strftime('%Y-%m-%d %H:%M:%S')])
    items = prepare(rows)
    done, blocked = {}, set()
    recovered = 0
    if args.execute:
        # Validate credentials before any ledger mutation. All paid pilots, including
        # --from-file runs, use the SAME production D1 counter; no local bypass.
        settings = review_settings()
        if store is None:
            from core.d1_client import D1Client
            store = ReviewStore(D1Client().query)
        store.ensure()
        recovered = store.recover_overloaded()
        labels = PaperLabelStore(store.query)
        labels_updated = labels.sync_completed()
        done, blocked = store.completed(), store.blocked_fingerprints()
    due = [i for i in items if i['fingerprint'] not in done and i['fingerprint'] not in blocked]
    selected = due[:args.pilot_limit] if args.pilot_limit else due
    calls, results = [], []
    uncertain = False
    planned = batches(selected, args.batch_size)
    if args.execute:
        try:
            for batch in planned[:args.max_calls]:
                owner = uuid.uuid4().hex
                while True:
                    wait = store.acquire_gate(owner)
                    if not wait:
                        break
                    time.sleep(min(wait, REQUEST_SPACING_SECONDS))
                try:
                    request_time = datetime.now(BJT)
                    request_day = request_time.date().isoformat()
                    # Avoid carrying a reserved request across midnight; no refund/retry.
                    if request_time.hour == 23 and request_time.minute >= 57:
                        break
                    # Per-run pacing must NOT replace the shared daily ceiling.
                    batch_id = store.claim(batch, request_day, DAILY_REQUEST_HARD_LIMIT)
                    if not batch_id:
                        break
                    calls.append({'batch': batch_id, 'papers': len(batch), 'status': 'started'})
                    if datetime.now(BJT).date().isoformat() != request_day:
                        raise RuntimeError('Date changed after request reservation; stopped without refund')
                    reviewed, receipt = model_call(batch, settings)
                    for review in reviewed:
                        review['model'] = settings['model']
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    # Save each validated response immediately, including if a later batch fails.
                    (args.output.parent / (batch_id + '-receipt.json')).write_text(
                        json.dumps({'reviews': reviewed, 'receipt': receipt}, ensure_ascii=False, indent=2), encoding='utf-8')
                    store.finish(batch_id, reviewed)
                    labels_updated += labels.sync_completed()
                    results.extend(reviewed)
                    calls[-1].update({'status': 'completed', **receipt})
                except GeminiHTTPError as error:
                    store.record_failure(batch_id, error.receipt)
                    calls[-1]['failureReceipt'] = error.receipt
                    raise
                finally:
                    # A process crash leaves the lock held. Never auto-expire it.
                    store.release_gate(owner)
        except RuntimeError as error:
            uncertain = True
            if calls:
                calls[-1]['status'] = 'uncertain'
                calls[-1]['error'] = str(error)
            else:
                print(json.dumps({'checkpointError': str(error)}))
    reviewed = [done[i['fingerprint']] for i in items if i['fingerprint'] in done] + results
    report = {'generatedAt': now.isoformat(), 'scope': 'push_abc_labels',
        'rolloutSince': args.since,
        'sourceRows': len(items), 'firstSeenToday': sum(str(i['firstSeen'] or '')[:10] == day for i in items),
        'alreadyReviewed': sum(i['fingerprint'] in done for i in items), 'uncertainHeld': sum(i['fingerprint'] in blocked for i in items),
        'overloadedBatchesRequeued': recovered,
        'labelsUpdated': labels_updated if args.execute else 0,
        'selectedForThisRun': len(selected), 'pilot': args.pilot_limit is not None or bool(args.from_file),
        'mode': 'execute' if args.execute else 'prepare_only', 'plannedCalls': len(planned), 'callLimit': args.max_calls,
        'dailyRequestHardLimit': DAILY_REQUEST_HARD_LIMIT,
        'rollingQuotaHours': ROLLING_QUOTA_HOURS,
        'minuteRequestHardLimit': MINUTE_REQUEST_HARD_LIMIT,
        'secondsAfterPreviousRequest': REQUEST_SPACING_SECONDS,
        'quotaTimezone': 'Asia/Shanghai',
        'quotaScope': 'All Push paper review executions including manual and file pilots; other projects are not counted',
        'apiAttempts': len(calls), 'callReceipts': calls, 'reviewedRows': len(reviewed),
        'remainingRows': len(items) - len(reviewed), 'apiFailure': uncertain,
        'pilotComplete': args.execute and args.pilot_limit is not None and bool(selected)
                         and len(results) == len(selected) and not uncertain,
        'coverageComplete': args.execute and len(reviewed) == len(items) and not uncertain,
        'reviews': reviewed, 'unreviewedIds': [i['id'] for i in items if i['id'] not in {r['id'] for r in reviewed}],
        'proposedGrades': {g: sum(r['proposedGrade'] == g for r in reviewed) for g in 'ABC'},
        'boundary': 'Push-owned ABC tag suggestions use supplied feed excerpts only. Metadata-only cannot establish a grade. Keywords, collection state and delivery state are unchanged. Unreviewed, stale and failed rows receive no ABC tag. Later ingestion rounds resume retained pending work within the same shared request limits.'}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    public = {k: v for k, v in report.items() if k not in ('reviews', 'unreviewedIds', 'callReceipts')}
    (args.output.parent / 'status.json').write_text(json.dumps(public, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ('reviews', 'unreviewedIds')}, ensure_ascii=False, indent=2))
    if args.execute and not (report['pilotComplete'] if args.pilot_limit is not None else report['coverageComplete']):
        return 2
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except RuntimeError as error:
        print(json.dumps({'status': 'STOPPED', 'reason': str(error)}, ensure_ascii=False))
        raise SystemExit(2)

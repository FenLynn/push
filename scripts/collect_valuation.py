"""Small lossless native-frequency valuation archive, exclusively KV."""
import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.valuation_kv import ValuationArchive, PREFIX
from core.valuation_sources import ValuationClient, CSI_CODES, CSI_HISTORY_CODES, FUNDDB_CODES, METRICS
from core.market_native_recovery import MarketNativeClient, INDEX_VALUATIONS
from core.macro_core_kv import MemoryKV


def recent_and_recovered(rows, start, gaps, metric):
    """Only an exact same-source native observation can repair an old null.

    Good historical values stay frozen, even when the provider's latest decade
    response contains revised old values. Full revision review needs --backfill.
    """
    repaired = [row for row in rows if row['date'] < start and row['date'] in gaps
                and row['values'].get(metric) is not None]
    return [row for row in rows if row['date'] >= start] + repaired, len(repaired)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--backfill', action='store_true')
    parser.add_argument('--report')
    parser.add_argument('--staging-dir')
    parser.add_argument('--write-budget', type=int, default=100)
    parser.add_argument('--daily-write-budget', type=int, default=150)
    parser.add_argument('--source', choices=['all', 'industries', 'csi', 'legu', 'history', 'funddb'], default='all')
    args = parser.parse_args()
    if args.dry_run:
        kv = MemoryKV()
    else:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=False)
        from core.kv_client import CloudflareKVClient
        class ValuationKV(CloudflareKVClient):
            def delete(self, key):
                if not key.startswith(PREFIX):
                    raise ValueError('Only superseded valuation parts can be deleted')
                from urllib.parse import quote
                url = f'{self.API_BASE}/accounts/{self.account_id}/storage/kv/namespaces/{self.namespace_id}/values/{quote(key, safe="")}'
                response = self.transport.delete(url, headers={'Authorization': 'Bearer ' + self.api_token}, timeout=self.timeout_seconds)
                return {'success': response.status_code in (200, 404)}
        kv = ValuationKV(timeout_seconds=40, direct=True)
    archive, client, errors = ValuationArchive(kv), ValuationClient(), {}
    if args.staging_dir and archive.restore_staging(args.staging_dir):
        print('Restored verified compact valuation retry staging', flush=True)
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
    day = dt.date.fromisoformat(today)
    try:
        decade = day.replace(year=day.year - 10).isoformat()
    except ValueError:
        decade = day.replace(year=day.year - 10, day=28).isoformat()
    def history_start(source, code):
        prior = archive.manifest['objects'].get(source + ':' + code)
        return decade if args.backfill or not prior else max(decade,
            (dt.date.fromisoformat(prior['lastDate']) - dt.timedelta(days=14)).isoformat())
    if args.source in ('all', 'history'):
        starts = {code: history_start('csi_history', code) for code in CSI_HISTORY_CODES}
        funddb_start = history_start('funddb_daily', '399006')
        try:
            sessions = client.trading_dates(min([*starts.values(), funddb_start]), today)
        except Exception as exc:
            sessions = None
            for key in [*('csi_history_' + code for code in CSI_HISTORY_CODES), 'funddb_daily']:
                archive.source_status(key, exc); errors[key] = str(exc)[:200]
        if sessions:
            for code, start in starts.items():
                key = 'csi_history_' + code
                try:
                    time.sleep(1)
                    objects, rows = client.csi_history(code, start, today, sessions)
                    archive.upsert('csi_history', objects, rows); archive.source_status(key)
                    print(json.dumps({'source': 'csi_history', 'code': code, 'rows': len(rows),
                        'first': rows[0]['date'], 'last': rows[-1]['date']}), flush=True)
                except Exception as exc:
                    archive.source_status(key, exc); errors[key] = str(exc)[:200]
            try:
                objects, rows = client.funddb_chinext(sessions)
                # Public endpoint returns a rolling decade. Routine reads only
                # update the overlap; closed compressed years are not rewritten.
                rows = [row for row in rows if row['date'] >= funddb_start]
                if not rows:
                    raise ValueError('Public ChiNext recent history unavailable')
                archive.upsert('funddb_daily', objects, rows); archive.source_status('funddb_daily')
                print(json.dumps({'source': 'funddb_daily', 'code': '399006', 'rows': len(rows),
                    'first': rows[0]['date'], 'last': rows[-1]['date']}), flush=True)
            except Exception as exc:
                archive.source_status('funddb_daily', exc); errors['funddb_daily'] = str(exc)[:200]
    if args.source in ('all', 'funddb'):
        tasks = []
        for source, metric in [('funddb_pb', 'pb'), ('funddb_yield', 'xilv')]:
            for code in FUNDDB_CODES:
                start = history_start(source, code)
                field = 'pb' if metric == 'pb' else 'dividend_yield'
                gaps = archive.null_dates(source, code, field, start)
                tasks.append((source, metric, code, start, gaps))
        try:
            sessions = client.trading_dates(min(min([start, *gaps]) for _, _, _, start, gaps in tasks), today)
        except Exception as exc:
            sessions = None
            for source, _, code, _, _ in tasks:
                key = source + '_' + code; archive.source_status(key, exc); errors[key] = str(exc)[:200]
        if sessions:
            for source, metric, code, start, gaps in tasks:
                key = source + '_' + code
                try:
                    time.sleep(.4)
                    objects, rows = client.funddb_history(code, metric, sessions)
                    rows, recovered = recent_and_recovered(rows, start, gaps,
                        'pb' if metric == 'pb' else 'dividend_yield')
                    if not rows:
                        raise ValueError('Public index recent PB/dividend history unavailable')
                    archive.upsert(source, objects, rows); archive.source_status(key)
                    print(json.dumps({'source': source, 'code': code, 'rows': len(rows),
                        'first': min(row['date'] for row in rows), 'last': max(row['date'] for row in rows),
                        'historicalGapsRechecked': len(gaps), 'historicalGapsRecovered': recovered,
                        'historicalGapsRemaining': len(gaps) - recovered}), flush=True)
                except Exception as exc:
                    archive.source_status(key, exc); errors[key] = str(exc)[:200]
    if args.source in ('all', 'industries'):
        source = 'em_industry'
        try:
            previous = [v['lastDate'] for v in archive.manifest['objects'].values() if v['sourceId'] == source]
            start = '2017-01-01' if args.backfill or not previous else (dt.date.fromisoformat(max(previous)) - dt.timedelta(days=14)).isoformat()
            for objects, rows in client.industries(start, today):
                archive.upsert(source, objects, rows)
                print(json.dumps({'source': source, 'year': rows[0]['date'][:4], 'rows': len(rows), 'objects': len(objects)}), flush=True)
            archive.source_status(source)
        except Exception as exc:
            archive.source_status(source, exc); errors[source] = str(exc)[:200]
    if args.source in ('all', 'csi'):
        for code in CSI_CODES:
            time.sleep(1)
            try:
                objects, rows = client.csi(code)
                archive.upsert('csi', objects, rows)
                archive.source_status('csi_' + code)
            except Exception as exc:
                archive.source_status('csi_' + code, exc); errors['csi_' + code] = str(exc)[:200]
    if args.source in ('all', 'legu'):
        native = MarketNativeClient()
        for symbol, (code, label) in {**INDEX_VALUATIONS, 'sh000300': ('000300.SH', '沪深300')}.items():
            try:
                payload, url = native.legu('sz50-ttm-lyr', 'stockdata/index-basic-pe', {'indexCode': code})
                fields = {'addTtmPe': 'weighted_pe', 'middleTtmPe': 'median_pe'}
                meta = {'label': label, 'symbol': symbol, 'kind': 'core', 'frequency': 'monthly', 'provider': '乐咕公开月度快照',
                    'sourceUrl': url + '?indexCode=' + code, 'metrics': {v: METRICS[v] for v in fields.values()},
                    'definition': '公开历史快照，非完整日线；不与日度序列混算分位。', 'focus': ''}
                from core.valuation_sources import finite
                rows = [{'code': symbol, 'date': item['date'], 'values': {v: finite(item.get(k)) for k, v in fields.items()}} for item in payload['data']]
                archive.replace_monthly_snapshot('legu_monthly', {symbol: meta}, rows)
                latest = max(rows, key=lambda r: r['date'])
                archive.upsert('legu_observed', {symbol: {**meta, 'frequency': 'daily', 'provider': '乐咕当日观测归档',
                    'definition': '仅自本站开始采集的真实当日观测，不含十年历史日线；不从月度插值。'}}, [latest])
                archive.source_status('legu_' + symbol)
            except Exception as exc:
                archive.source_status('legu_' + symbol, exc); errors['legu_' + symbol] = str(exc)[:200]
        try:
            payload, url = native.legu('shanghaiPE', 'stock-data/market-pe', {'marketId': '1'})
            from core.valuation_sources import finite
            meta = {'label': '上证指数', 'symbol': 'sh000001', 'kind': 'core', 'frequency': 'monthly', 'provider': '乐咕市场平均PE月度快照',
                'sourceUrl': url + '?marketId=1', 'metrics': {'pe': {'label': '市场平均PE', 'unit': '倍'}},
                'definition': '上证市场平均PE；非其他指数的TTM整体PE。公开月度快照，不补日线。', 'focus': ''}
            rows = [{'code': 'sh000001', 'date': item['date'], 'values': {'pe': finite(item.get('pe'))}} for item in payload['data']]
            archive.replace_monthly_snapshot('legu_monthly', {'sh000001': meta}, rows)
            archive.upsert('legu_observed', {'sh000001': {**meta, 'frequency': 'daily', 'provider': '乐咕当日观测归档',
                'definition': '上证市场平均PE，自本站开始采集的当日观测，不补造历史日线。'}}, [max(rows, key=lambda r: r['date'])])
            archive.source_status('legu_sh000001')
        except Exception as exc:
            archive.source_status('legu_sh000001', exc); errors['legu_sh000001'] = str(exc)[:200]
    staging = archive.save_staging(args.staging_dir) if args.staging_dir else None
    try:
        result = archive.publish_with_conflict_retry(write_budget=args.write_budget, daily_write_budget=args.daily_write_budget)
        if staging:
            staging.unlink(missing_ok=True)
    except Exception as exc:
        if not staging:
            raise
        staging = archive.save_staging(args.staging_dir)
        errors['publication'] = str(exc)[:250]
        result = {'storage': 'kv', 'status': 'publication_pending', 'objects': len(archive.manifest['objects']),
                  'retainedPreviousManifest': True, 'retryStagingBytes': staging.stat().st_size}
    result.update(errors=errors, mode='dry-run' if args.dry_run else 'pending' if 'publication' in errors else 'published', coverage=[{k: v.get(k) for k in ('sourceId', 'code', 'label', 'kind', 'frequency', 'count', 'firstDate', 'lastDate')} for v in archive.manifest['objects'].values()])
    if args.report:
        path = Path(args.report); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k != 'coverage'}, ensure_ascii=False), flush=True)
    # Individual missing optional official files retain their prior data; a new
    # source failure is explicit in the report, not fabricated as an empty success.
    return int(not archive.manifest['objects'] or 'em_industry' in errors or 'publication' in errors
        or any(key.startswith(('csi_history_', 'funddb_')) for key in errors))


if __name__ == '__main__':
    raise SystemExit(main())

import datetime as dt
import json
import sqlite3
import subprocess
import sys
import unittest

from core.finance_funding import (ETF_NAMES, PublicFundingClient, derive_observations,
    parse_sse_etf, parse_szse_etf, parse_szse_margin, parse_cap)
from core.data_archive import DataArchive, _iso_now, _query_rows
import hashlib
import logging
from collections import defaultdict

# Frozen fixture used only to verify legacy storage behavior in local SQLite.
class FundingWriteQuotaExceeded(RuntimeError):
    """No retry until the provider's daily quota resets; keep the good KV copy."""


class FundingCollector:
    def __init__(self, client, public=None):
        self.client, self.public = client, public or PublicFundingClient()
        self.archive = DataArchive(client)
        self.log = logging.getLogger("funding")

    def query(self, sql, params=None):
        result = self.client.query(sql, params or [])
        if not result.get("success"):
            if "daily row write limit" in str(result.get("error", "")).lower():
                raise FundingWriteQuotaExceeded("D1 daily row write limit; resume on the next scheduled run after midnight UTC")
            raise RuntimeError("Funding archive write/read failed")
        return _query_rows(result)

    def initialize(self):
        if not self.archive.ensure_schema():
            raise RuntimeError("Funding archive unavailable")
        self.query("""CREATE TABLE IF NOT EXISTS finance_funding_raw (
            source TEXT NOT NULL, date TEXT NOT NULL, payload TEXT NOT NULL, fetched_at TEXT NOT NULL,
            PRIMARY KEY(source,date))""")
        self.query("""CREATE TABLE IF NOT EXISTS finance_funding_retry (
            source TEXT NOT NULL, date TEXT NOT NULL, failures INTEGER NOT NULL, retry_at TEXT NOT NULL,
            PRIMARY KEY(source,date))""")
        self.query("CREATE TABLE IF NOT EXISTS finance_funding_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def state(self, key, value=None):
        if value is not None:
            self.query("INSERT INTO finance_funding_state VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", [key, value])
            return value
        rows = self.query("SELECT value FROM finance_funding_state WHERE key=?", [key])
        return rows[0]["value"] if rows else ""

    def export_snapshot(self, kv_client, report):
        """One compact public-data snapshot; D1 remains the durable source of truth.

        Publish atomically to a single key, only when data/coverage changed. A
        failed export leaves the previous good snapshot and is retried next run.
        No credentials, portfolio or personal data are included.
        """
        if not kv_client or not kv_client.enabled:
            return {"status": "unconfigured"}
        series = []
        rows = self.query("SELECT * FROM data_series WHERE domain='finance' AND group_name='fundflow' ORDER BY id")
        observations = defaultdict(list)
        for row in self.query("SELECT series_id,observed_on,value FROM data_observations WHERE resolution='daily' AND series_id LIKE 'finance.fundflow.all.%' ORDER BY observed_on"):
            observations[row["series_id"]].append([row["observed_on"], row["value"]])
        for row in rows:
            series.append({key: row.get(key, "") for key in ("id", "domain", "label", "location", "metric", "frequency", "unit", "source", "quality")} |
                          {"group": "fundflow", "points": observations[row["id"]]})
        # A public-data backfill may reach KV before D1's free daily write
        # allowance resets. Retain only the older prefix; never fill interior
        # gaps that could be deliberate source corrections/retractions.
        previous = kv_client.get("dashboard:funding:v1")
        if not previous.get("success") and previous.get("error") != "not found":
            return {"status": "retry", "reason": "previous snapshot unavailable"}
        if previous.get("success"):
            try:
                older = {row["id"]: row for row in json.loads(previous["value"])["payload"]["series"]}
                for row in series:
                    points = row["points"]
                    prefix = [point for point in older.get(row["id"], {}).get("points", [])
                              if not points or point[0] < points[0][0]]
                    row["points"] = prefix + points
            except (KeyError, TypeError, ValueError):
                return {"status": "retry", "reason": "previous snapshot invalid"}
        payload = {"version": 1, "through": report["through"], "coverage": report["coverage"], "tradingDays": report["tradingDays"], "series": series}
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        if self.state("snapshot_hash") == digest:
            return {"status": "unchanged", "series": len(series)}
        envelope = json.dumps({"generatedAt": _iso_now(), "revision": digest, "payload": payload}, ensure_ascii=False, separators=(",", ":"))
        result = kv_client.put("dashboard:funding:v1", envelope)
        if not result.get("success"):
            self.log.warning("Funding KV snapshot unavailable; D1 and old snapshot retained")
            return {"status": "retry"}
        self.state("snapshot_hash", digest)
        return {"status": "updated", "series": len(series), "bytes": len(envelope.encode("utf-8"))}

    def save_raw(self, source, records, now):
        for offset in range(0, len(records), 20):
            batch = list(records.items())[offset:offset + 20]
            params = [value for date, payload in batch for value in (source, date, json.dumps(payload, sort_keys=True), now)]
            self.query("INSERT INTO finance_funding_raw (source,date,payload,fetched_at) VALUES " +
                       ",".join(["(?,?,?,?)"] * len(batch)) +
                       " ON CONFLICT(source,date) DO UPDATE SET payload=excluded.payload,fetched_at=excluded.fetched_at", params)

    def save_observations(self, rows):
        # A bound JSON array avoids D1's 100-parameter ceiling without hundreds
        # of small HTTP writes. Each bounded batch is one atomic SQL statement.
        # https://developers.cloudflare.com/d1/sql-api/query-json/
        for offset in range(0, len(rows), 500):
            batch = [[row[key] for key in ("series_id", "observed_on", "resolution", "value", "source_date", "quality", "collected_at")]
                     for row in rows[offset:offset + 500]]
            self.query("""INSERT INTO data_observations
                (series_id,observed_on,resolution,value,source_date,quality,collected_at)
                SELECT json_extract(value,'$[0]'),json_extract(value,'$[1]'),json_extract(value,'$[2]'),
                       json_extract(value,'$[3]'),json_extract(value,'$[4]'),json_extract(value,'$[5]'),json_extract(value,'$[6]')
                FROM json_each(?) WHERE true
                ON CONFLICT(series_id,observed_on,resolution) DO UPDATE SET
                    value=excluded.value,source_date=excluded.source_date,
                    quality=excluded.quality,collected_at=excluded.collected_at
                WHERE data_observations.value IS NOT excluded.value
                   OR data_observations.source_date IS NOT excluded.source_date
                   OR data_observations.quality IS NOT excluded.quality""",
                [json.dumps(batch, ensure_ascii=False, separators=(",", ":"), allow_nan=False)])
        return len(rows)

    def run(self, through, budget=8, years=3, force_refresh=False, kv_client=None):
        self.initialize()
        now = _iso_now()
        # Extra warm-up covers 20-trading-day rolling metrics at the left edge.
        start = (dt.date.fromisoformat(through) - dt.timedelta(days=366 * years + 45)).isoformat()
        raw = defaultdict(dict)
        fetched = {}
        for row in self.query("SELECT * FROM finance_funding_raw WHERE date >= ?", [start]):
            raw[row["source"]][row["date"]] = json.loads(row["payload"])
            fetched[(row["source"], row["date"])] = row["fetched_at"]
        midnight = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        needs_refresh = lambda source, date: force_refresh or fetched.get((source, date), "") < midnight
        errors = []
        try:
            calendar_start = self.state("calendar_start")
            # The complete calendar is acquired once. Afterwards only recent
            # published dates are requested, including a small revision window.
            recent_start = (dt.date.fromisoformat(max(raw["margin_sh"])) - dt.timedelta(days=7)).isoformat() if raw["margin_sh"] else start
            fetch_start = max(start, recent_start) if calendar_start and calendar_start <= start else start
            calendar = self.public.margin_calendar(fetch_start, through)
            calendar = {date: value for date, value in calendar.items() if start <= date <= through}
            self.save_raw("margin_sh", {date: value for date, value in calendar.items()
                                        if raw["margin_sh"].get(date) != value}, now)
            raw["margin_sh"].update(calendar)
            if fetch_start == start:
                self.state("calendar_start", start)
        except Exception as exc:
            errors.append("margin_sh")
            self.log.warning("margin_sh: %s", exc)
        dates = sorted(raw["margin_sh"])
        if not dates:
            raise RuntimeError("No validated trading calendar; refusing fabricated business days")
        retries = {(row["source"], row["date"]): row for row in self.query("SELECT * FROM finance_funding_retry")}
        for source in ("etf_sh", "etf_sz", "margin_sz", "cap"):
            consecutive_errors = 0
            pending = {}
            missing = [date for date in reversed(dates) if date not in raw[source]]
            # Once a day, recheck three published dates for source corrections.
            # Backfill rounds do not repeatedly fetch the same recent data.
            refresh = [date for date in dates[-3:] if date in raw[source] and needs_refresh(source, date)]
            candidates = refresh + missing
            used = 0
            for date in candidates:
                retry = retries.get((source, date), {})
                if retry.get("retry_at", "") > now:
                    continue
                if used >= budget + len(refresh):
                    break
                used += 1
                try:
                    value = self.public.day(source, date)
                    pending[date] = value
                    if len(pending) >= 20:
                        self.save_raw(source, pending, now)
                        pending.clear()
                    raw[source][date] = value
                    consecutive_errors = 0
                    if retry:
                        self.query("DELETE FROM finance_funding_retry WHERE source=? AND date=?", [source, date])
                except Exception as exc:
                    errors.append(f"{source}:{date}")
                    count = int(retry.get("failures", 0)) + 1
                    retry_at = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=min(168, 2 ** count))).isoformat().replace("+00:00", "Z")
                    self.query("INSERT INTO finance_funding_retry VALUES (?,?,?,?) ON CONFLICT(source,date) DO UPDATE SET failures=excluded.failures,retry_at=excluded.retry_at", [source, date, count, retry_at])
                    self.log.warning("%s %s: %s", source, date, exc)
                    consecutive_errors += 1
                    if consecutive_errors >= 3:
                        break  # Source outage: don't spend the whole run timing out every historical date.
            if pending:
                self.save_raw(source, pending, now)
        # Fetch NAV only for the share-history window already acquired, not 8 full histories every run.
        nav_errors = 0
        for code in ETF_NAMES:
            source = f"nav_{code}"
            share_source = "etf_sz" if code == "159919" else "etf_sh"
            needed = [date for date in raw[share_source] if date not in raw[source] or date in dates[-3:] and needs_refresh(source, date)]
            if not needed:
                continue
            try:
                ranges = []
                for date in sorted(needed):
                    if not ranges or (dt.date.fromisoformat(date) - dt.date.fromisoformat(ranges[-1][1])).days > 10:
                        ranges.append([date, date])
                    else:
                        ranges[-1][1] = date
                records = {}
                for begin, end in reversed(ranges[-4:]):
                    records.update(self.public.nav(code, begin, end))
                if not records:
                    raise ValueError("Empty NAV history")
                self.save_raw(source, records, now)
                raw[source].update(records)
                nav_errors = 0
            except Exception as exc:
                errors.append(source)
                self.log.warning("%s: %s", source, exc)
                nav_errors += 1
                if nav_errors >= 3:
                    break
        values, specs = derive_observations(raw)
        existing = {(r["series_id"], r["observed_on"]): (r["value"], r["quality"])
                    for r in self.query("SELECT o.series_id,o.observed_on,o.value,o.quality FROM data_observations o JOIN data_series s ON s.id=o.series_id WHERE s.group_name='fundflow' AND o.resolution='daily' AND o.observed_on>=?", [start])}
        known = {r["id"]: r for r in self.query("SELECT * FROM data_series WHERE group_name='fundflow'")}
        observations = []
        for metric, points in values.items():
            spec = specs[metric]
            sid = f"finance.fundflow.all.{metric}"
            metadata_changed = sid not in known or any(known[sid].get(key) != spec[key] for key in ("label", "unit", "source", "quality"))
            if metadata_changed and not self.archive._upsert_series({"id": sid, "domain": "finance", "group_name": "fundflow", "metric": metric, "frequency": "daily", **spec}):
                raise RuntimeError("Could not register funding metric")
            for date, value in points.items():
                if existing.get((sid, date)) != (value, spec["quality"]):
                    observations.append({"series_id": sid, "observed_on": date, "resolution": "daily", "value": value,
                                         "source_date": date, "quality": spec["quality"], "collected_at": now})
        saved = self.save_observations(observations)
        if saved != len(observations):
            raise RuntimeError("Incomplete funding write; next run will retry")
        # A source revision can invalidate an earlier estimate (e.g. a split).
        # Retract only derived points inside the recomputable window. Source
        # outages retain their raw cache, so they do not trigger deletions.
        removed = 0
        for (sid, date), _ in existing.items():
            meta = known.get(sid, {})
            metric = meta.get("metric", "")
            warmup = 20 if metric.endswith("_20d") else 5 if metric.endswith("_5d") else 1
            if meta.get("quality") not in ("derived", "estimated") or len(dates) <= warmup or date < dates[warmup]:
                continue
            if date <= dates[-1] and date not in values.get(metric, {}):
                self.query("DELETE FROM data_observations WHERE series_id=? AND observed_on=? AND resolution='daily'", [sid, date])
                removed += 1
        report = {"through": dates[-1], "tradingDays": len(dates), "coverage": {key: len(raw[key]) for key in ("etf_sh", "etf_sz", "margin_sz", "cap", *[f"nav_{code}" for code in ETF_NAMES])}, "changed": saved, "retracted": removed, "errors": errors}
        self.archive.record_run("finance", "fundflow", "partial" if errors else "success", saved, json.dumps(report, ensure_ascii=False))
        # Keep daily history (not monthly averages of flows) for up to ten years.
        cutoff = (dt.date.fromisoformat(through) - dt.timedelta(days=3660)).isoformat()
        self.query("DELETE FROM finance_funding_raw WHERE date < ?", [cutoff])
        self.query("DELETE FROM finance_funding_retry WHERE date < ?", [start])
        self.query("DELETE FROM data_observations WHERE observed_on < ? AND series_id IN (SELECT id FROM data_series WHERE group_name='fundflow')", [cutoff])
        report["snapshot"] = self.export_snapshot(kv_client, report)
        return report


class SQLiteClient:
    enabled = True

    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row

    def query(self, sql, params=None):
        try:
            cursor = self.db.execute(sql, params or [])
            rows = [dict(row) for row in cursor.fetchall()]
            self.db.commit()
            return {"success": True, "data": [{"results": rows}]}
        except Exception as exc:
            return {"success": False, "error": str(exc)}


def sample(days=25):
    dates = [(dt.date(2026, 9, 1) + dt.timedelta(days=i)).isoformat() for i in range(days)]
    raw = {key: {} for key in ("margin_sh", "margin_sz", "etf_sh", "etf_sz", "cap")}
    for i, date in enumerate(dates):
        raw["margin_sh"][date] = {"balance": 1000 + 2 * i, "buy": 30}
        raw["margin_sz"][date] = {"balance": 500 + i, "buy": 10}
        raw["cap"][date] = {"total": 100000 + i, "float": 80000, "turnover": 800}
        raw["etf_sh"][date] = {code: 100 + i for code in ETF_NAMES if code != "159919"}
        raw["etf_sz"][date] = {"159919": 100 + i}
        for code in ETF_NAMES:
            raw.setdefault(f"nav_{code}", {})[date] = 2
    return dates, raw


class FixturePublic:
    def __init__(self, raw):
        self.raw, self.calls, self.failed = raw, [], set()

    def margin_calendar(self, start, end):
        return {d: v for d, v in self.raw["margin_sh"].items() if start <= d <= end}

    def day(self, source, date):
        self.calls.append((source, date))
        if source in self.failed:
            raise RuntimeError("fixture unavailable")
        return self.raw[source][date]

    def nav(self, code, start, end):
        return {d: v for d, v in self.raw[f"nav_{code}"].items() if start <= d <= end}


class FundingTests(unittest.TestCase):
    def test_live_increment_is_idempotent_and_joins_only_real_sessions(self):
        from core.finance_book import Book
        from core.finance_codec import FUND
        from scripts.collect_funding import collect
        dates, raw = sample(30)
        values, specs = derive_observations(raw)
        book = Book('market')
        book.meta['funding'] = dict(series={FUND+k:m for k,m in specs.items()},coverage={})
        for k, entries in values.items():
            book.rows[FUND+k] = {d:{'value':v} for d,v in entries.items() if d < dates[-1]}
        client = FixturePublic(raw)
        changed, errors = collect(book,client,dates[-1])
        self.assertGreater(changed,0)
        self.assertFalse(errors)
        for key, entries in values.items():
            self.assertEqual(book.rows[FUND+key][dates[-1]]['value'],entries[dates[-1]],key)
        self.assertEqual(collect(book,client,dates[-1]),(0,[]))
        raw['margin_sh'][dates[-1]]['balance'] += 10
        collect(book,client,dates[-1])
        row=book.rows[FUND+'margin_balance'][dates[-1]]
        self.assertEqual(row['revisions'][0]['value'],values['margin_balance'][dates[-1]])
        self.assertEqual(collect(book,client,dates[-1]),(0,[]))
        del raw['margin_sh'][dates[-2]]
        with self.assertRaises(ValueError):
            collect(book,client,dates[-1])

    def test_write_quota_has_explicit_deferred_failure(self):
        client = SQLiteClient()
        client.query = lambda *args: {"success": False, "error": "Your account has exceeded D1's free tier daily row write limit."}
        with self.assertRaises(FundingWriteQuotaExceeded):
            FundingCollector(client).query("SELECT 1")

    def test_collector_does_not_import_full_finance_or_template_stack(self):
        code = '''
import importlib.abc, sys
class BlockHeavy(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname.split('.')[0] in {'sources', 'jinja2', 'matplotlib', 'akshare'}:
            raise ModuleNotFoundError('Heavy import forbidden: ' + fullname)
sys.meta_path.insert(0, BlockHeavy())
from scripts.collect_funding import collect
'''
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_nav_honors_server_page_size_not_request_size(self):
        public = PublicFundingClient()
        calls = []
        def get(url, params, referer):
            page = params["pageIndex"]
            calls.append(page)
            dates, _ = sample(25)
            rows = dates[(page - 1) * 20:page * 20]
            return {"ErrCode": 0, "PageIndex": page, "PageSize": 20, "TotalCount": 25,
                    "Data": {"LSJZList": [{"FSRQ": date, "DWJZ": "2.5", "LJJZ": "9.9"} for date in rows]}}
        public.get = get
        result = public.nav("510050", "2026-09-01", "2026-09-30")
        self.assertEqual(calls, [1, 2])
        self.assertEqual(len(result), 25)
        self.assertEqual(result["2026-09-25"], 2.5)

    def test_units_and_date_validation(self):
        date = "2026-11-30"
        rows = [{"SEC_CODE": code, "STAT_DATE": date, "TOT_VOL": "10000"} for code in ETF_NAMES if code != "159919"]
        self.assertEqual(parse_sse_etf({"result": rows}, date)["510050"], 1)
        table = [{"metadata": {"cols": {"current_size": "基金规模<br>(万份)"}}, "data": [{"fund_code": "159919", "size_date": date, "current_size": "10,000"}]}]
        self.assertEqual(parse_szse_etf(table, date), {"159919": 1})
        with self.assertRaises(ValueError): parse_szse_etf(table, "2026-11-27")
        table[0]["metadata"]["cols"]["current_size"] = "份"
        with self.assertRaises(ValueError): parse_szse_etf(table, date)
        with self.assertRaises(ValueError): parse_szse_margin([{"metadata": {"subname": "2026-11-27"}}], date)
        with self.assertRaises(ValueError): parse_cap({"result": []}, date)

    def test_same_day_flows_rolling_and_missing_not_zero(self):
        dates, raw = sample()
        values, specs = derive_observations(raw)
        self.assertEqual(values["margin_net"][dates[-1]], 3)
        self.assertEqual(values["margin_net_20d"][dates[-1]], 60)
        self.assertEqual(values["basket_flow"][dates[-1]], 16)
        self.assertEqual(values["basket_flow_5d"][dates[-1]], 80)
        self.assertEqual(specs["basket_flow"]["quality"], "estimated")
        del raw["margin_sz"][dates[-2]]
        del raw["etf_sz"][dates[-2]]
        values, _ = derive_observations(raw)
        self.assertNotIn(dates[-1], values["margin_net"])
        self.assertNotIn(dates[-2], values["margin_balance"])
        self.assertNotIn(dates[-1], values["basket_flow"])
        self.assertNotIn(dates[-1], values["basket_flow_5d"])
        self.assertIn(dates[-1], values["etf_510050_flow"])

    def test_nav_and_share_anomaly_never_silently_filled(self):
        dates, raw = sample()
        del raw["nav_510050"][dates[-1]]
        raw["etf_sh"][dates[-1]]["510300"] *= 2
        values, _ = derive_observations(raw)
        self.assertNotIn(dates[-1], values["etf_510050_flow"])
        self.assertIn(dates[-1], values["etf_510300_flow"])
        self.assertEqual(values["etf_510300_share_alert"][dates[-1]], 1)
        self.assertNotIn(dates[-1], values["basket_flow"])
        self.assertIn(dates[-1], values["etf_510300_shares"])

    def test_progressive_backfill_idempotency_failure_preserves_cache(self):
        dates, raw = sample(12)
        public, client = FixturePublic(raw), SQLiteClient()
        collector = FundingCollector(client, public)
        first = collector.run(dates[-1], budget=4)
        self.assertEqual(first["coverage"]["etf_sh"], 4)
        second = collector.run(dates[-1], budget=4)
        self.assertEqual(second["coverage"]["etf_sh"], 8)
        collector.run(dates[-1], budget=4)
        unchanged = collector.run(dates[-1], budget=4)
        self.assertEqual(unchanged["changed"], 0)
        count = client.db.execute("SELECT count(*) FROM data_observations").fetchone()[0]
        public.failed = {"margin_sz", "etf_sh"}
        failed = collector.run(dates[-1], budget=4, force_refresh=True)
        self.assertTrue(failed["errors"])
        self.assertEqual(client.db.execute("SELECT count(*) FROM data_observations").fetchone()[0], count)
        self.assertEqual(failed["changed"], 0)

    def test_generic_retention_does_not_average_funding_flows(self):
        client = SQLiteClient()
        archive = DataArchive(client)
        archive.ensure_schema()
        archive._upsert_series({"id": "fund", "domain": "finance", "group_name": "fundflow", "label": "test", "metric": "net", "frequency": "daily", "source": "test"})
        archive._upsert_observations([{"series_id": "fund", "observed_on": "2020-01-02", "resolution": "daily", "value": -3, "collected_at": "2020-01-03"}])
        archive.run_retention()
        self.assertEqual(client.db.execute("SELECT resolution,value FROM data_observations").fetchall()[0][:], ("daily", -3))

    def test_large_creation_revision_is_retained_with_a_review_flag(self):
        dates, raw = sample(25)
        public, client = FixturePublic(raw), SQLiteClient()
        collector = FundingCollector(client, public)
        collector.run(dates[-1], budget=25)
        raw["etf_sh"][dates[-1]]["510050"] *= 2
        report = collector.run(dates[-1], budget=25, force_refresh=True)
        self.assertGreater(report["changed"], 0)
        row = client.db.execute("SELECT value FROM data_observations WHERE series_id=? AND observed_on=?", ("finance.fundflow.all.basket_flow", dates[-1])).fetchone()
        self.assertIsNotNone(row)
        alert = client.db.execute("SELECT value FROM data_observations WHERE series_id=? AND observed_on=?", ("finance.fundflow.all.etf_510050_share_alert", dates[-1])).fetchone()
        self.assertEqual(alert[0], 1)

    def test_daily_cache_and_atomic_kv_snapshot(self):
        dates, raw = sample(25)
        public, client = FixturePublic(raw), SQLiteClient()
        class KV:
            enabled = True
            calls = []
            def get(self, key):
                return {"success": True, "value": json.dumps(self.calls[-1][1])} if self.calls else {"success": False, "error": "not found"}
            def put(self, key, value):
                self.calls.append((key, json.loads(value)))
                return {"success": True}
        kv = KV()
        collector = FundingCollector(client, public)
        first = collector.run(dates[-1], budget=25, kv_client=kv)
        self.assertEqual(first["snapshot"]["status"], "updated")
        public.calls.clear()
        again = collector.run(dates[-1], budget=25, kv_client=kv)
        self.assertEqual(public.calls, [], "same-day runs must not refetch already cached dates")
        self.assertEqual(again["snapshot"]["status"], "unchanged")
        self.assertEqual(len(kv.calls), 1)
        self.assertEqual(kv.calls[0][0], "dashboard:funding:v1")
        snapshot = kv.calls[0][1]["payload"]
        cap = next(row for row in snapshot["series"] if row["metric"] == "sse_total")
        self.assertEqual(len(cap["points"]), 25)
        self.assertEqual(cap["points"][0], [dates[0], 100000])

        # D1 catches up after quota recovery: a shorter archive must retain KV's
        # older prefix, but a deliberate interior deletion must stay deleted.
        client.db.execute("DELETE FROM data_observations WHERE observed_on < ?", (dates[5],))
        client.db.execute("DELETE FROM data_observations WHERE series_id='finance.fundflow.all.sse_total' AND observed_on=?", (dates[10],))
        client.db.commit()
        report = collector.export_snapshot(kv, first)
        self.assertEqual(report["status"], "updated")
        cap = next(row for row in kv.calls[-1][1]["payload"]["series"] if row["metric"] == "sse_total")
        self.assertEqual(cap["points"][0], [dates[0], 100000])
        self.assertNotIn(dates[10], [p[0] for p in cap["points"]])

    def test_backfill_batches_and_covers_nav_before_completion(self):
        dates, raw = sample(60)
        public, client = FixturePublic(raw), SQLiteClient()
        calls = []
        query = client.query
        def recorded(sql, params=None):
            calls.append(sql)
            return query(sql, params)
        client.query = recorded
        collector = FundingCollector(client, public)
        report = collector.run(dates[-1], budget=60)
        self.assertEqual(report["coverage"]["nav_510300"], 60)
        self.assertLessEqual(sum('INSERT INTO finance_funding_raw' in sql for sql in calls), 40)
        self.assertLess(sum('INSERT INTO data_observations' in sql for sql in calls), 12)
        self.assertEqual(client.db.execute("SELECT value FROM data_observations WHERE series_id=? ORDER BY observed_on DESC LIMIT 1", ("finance.fundflow.all.margin_balance",)).fetchone()[0], 1677)
        del raw["nav_510050"][dates[0]]
        fresh = FundingCollector(SQLiteClient(), FixturePublic(raw)).run(dates[-1], budget=60)
        self.assertLess(fresh["coverage"]["nav_510050"], fresh["tradingDays"])


if __name__ == "__main__":
    unittest.main()

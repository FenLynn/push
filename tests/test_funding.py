import datetime as dt
import json
import sqlite3
import subprocess
import sys
import unittest

from core.finance_funding import (ETF_NAMES, FundingCollector, FundingWriteQuotaExceeded, PublicFundingClient, derive_observations,
    parse_sse_etf, parse_szse_etf, parse_szse_margin, parse_cap)
from core.data_archive import DataArchive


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
from core.finance_funding import FundingCollector
from scripts.collect_funding import AuditDatabase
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

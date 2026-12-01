"""Funding archive entry point; uses the existing PUSH_ENV_FILE, never wrangler."""
import argparse
import datetime as dt
import json
import logging
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
from core.d1_client import D1Client
from core.finance_funding import FundingCollector, FundingWriteQuotaExceeded
from core.kv_client import CloudflareKVClient


class AuditDatabase:
    """Local public-data-only smoke test using exactly the D1 SQL path."""
    enabled = True

    def __init__(self, path=":memory:"):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row

    def query(self, sql, params=None):
        try:
            rows = [dict(row) for row in self.db.execute(sql, params or []).fetchall()]
            self.db.commit()
            return {"success": True, "data": [{"results": rows}]}
        except Exception as exc:
            return {"success": False, "error": str(exc)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--through", default=(dt.datetime.now(dt.timezone(dt.timedelta(hours=8))) - dt.timedelta(days=1)).date().isoformat())
    parser.add_argument("--budget", type=int, default=8, help="Missing trading days per source per run")
    parser.add_argument("--rounds", type=int, default=1, help="Bounded initial backfill rounds; raw cache is the checkpoint")
    parser.add_argument("--refresh", action="store_true", help="Recheck the latest three dates even if already fetched today")
    parser.add_argument("--dry-run", action="store_true", help="Public sources into local SQLite only; no Cloudflare writes")
    parser.add_argument("--audit-db", default=":memory:", help="Optional persistent public-data test cache, only with --dry-run")
    parser.add_argument("--kv-backfill", action="store_true", help="Explicit public-history recovery: read D1 raw data, collect into local SQLite, publish existing KV snapshot; no D1 writes")
    parser.add_argument("--direct-public", action="store_true", help="Use direct connections for public exchanges instead of a local proxy")
    args = parser.parse_args()
    if not args.dry_run:
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    logging.basicConfig(level=logging.INFO)
    if args.dry_run and args.kv_backfill:
        parser.error("--dry-run and --kv-backfill are mutually exclusive")
    if args.audit_db != ":memory:" and not (args.dry_run or args.kv_backfill):
        parser.error("--audit-db requires --dry-run or --kv-backfill")
    client = AuditDatabase(args.audit_db) if args.dry_run or args.kv_backfill else D1Client()
    if not client.enabled:
        raise RuntimeError("Existing D1 configuration is required")
    collector = FundingCollector(client)
    if args.direct_public:
        collector.public.session.trust_env = False
    kv = None if args.dry_run else CloudflareKVClient(timeout_seconds=90 if args.kv_backfill else 20)
    if args.kv_backfill:
        remote = D1Client()
        result = remote.query("SELECT source,date,payload,fetched_at FROM finance_funding_raw")
        if not result.get("success"):
            raise RuntimeError("Cannot read the existing public-data checkpoint")
        collector.initialize()
        for group in result.get("data", []):
            for row in group.get("results", []):
                client.db.execute("INSERT INTO finance_funding_raw VALUES (?,?,?,?) ON CONFLICT(source,date) DO UPDATE SET payload=excluded.payload,fetched_at=excluded.fetched_at WHERE excluded.fetched_at > finance_funding_raw.fetched_at",
                                  [row[key] for key in ("source", "date", "payload", "fetched_at")])
        client.db.commit()
    for step in range(max(1, min(args.rounds, 12))):
        try:
            report = collector.run(args.through, max(1, min(args.budget, 80)), force_refresh=args.refresh and step == 0, kv_client=kv)
        except FundingWriteQuotaExceeded as exc:
            logging.warning("%s. Existing raw checkpoint and KV snapshot are retained.", exc)
            print(json.dumps({"status": "deferred", "reason": "d1_daily_write_limit", "complete": False}), flush=True)
            return
        print(json.dumps({"round": step + 1, **report}, ensure_ascii=False), flush=True)
        if args.kv_backfill and report.get("snapshot", {}).get("status") not in ("updated", "unchanged"):
            raise RuntimeError("KV publication failed; local public history retained for retry")
        if all(count >= report["tradingDays"] for count in report["coverage"].values()) or report["changed"] == 0:
            break


if __name__ == "__main__":
    main()

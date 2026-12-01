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
from sources.finance.funding import FundingCollector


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
    parser.add_argument("--budget", type=int, default=24, help="Missing trading days per source per run")
    parser.add_argument("--dry-run", action="store_true", help="Public sources into local SQLite only; no Cloudflare writes")
    parser.add_argument("--audit-db", default=":memory:", help="Optional persistent public-data test cache, only with --dry-run")
    args = parser.parse_args()
    if not args.dry_run:
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    logging.basicConfig(level=logging.INFO)
    if args.audit_db != ":memory:" and not args.dry_run:
        parser.error("--audit-db requires --dry-run")
    client = AuditDatabase(args.audit_db) if args.dry_run else D1Client()
    if not client.enabled:
        raise RuntimeError("Existing D1 configuration is required")
    print(json.dumps(FundingCollector(client).run(args.through, max(1, min(args.budget, 80))), ensure_ascii=False))


if __name__ == "__main__":
    main()

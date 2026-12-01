"""Standalone public exchange funding archive. No investor-identity inference.

Raw records are kept independently of chart observations so gaps can be repaired
without re-downloading history. Never join different dates or fill missing flows.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import math
import time
from collections import defaultdict

import requests

from core.data_archive import DataArchive, _iso_now, _query_rows

ETF_NAMES = {
    "510050": "华夏上证50", "510300": "华泰柏瑞沪深300",
    "510310": "易方达沪深300", "510330": "华夏沪深300",
    "159919": "嘉实沪深300", "510500": "南方中证500",
    "512100": "南方中证1000", "588000": "华夏科创50",
}
SSE = "https://www.sse.com.cn/"
SZSE = "https://www.szse.cn/"
SOURCES = {
    "etf_sh": SSE + "assortment/fund/etf/list/scale/",
    "etf_sz": SZSE + "market/fund/volume/etf/index.html",
    "margin_sh": SSE + "market/othersdata/margin/sum/",
    "margin_sz": SZSE + "disclosure/margin/margin/index.html",
    "cap": SSE + "market/stockdata/overview/day/",
    "nav": "https://fundf10.eastmoney.com/",
}


def numeric(value, *, positive=False):
    number = float(str(value).replace(",", "").strip())
    if not math.isfinite(number) or (positive and number <= 0):
        raise ValueError("Invalid numeric observation")
    return number


def iso_date(value):
    text = str(value).strip()
    if len(text) == 8 and text.isdigit():
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return dt.date.fromisoformat(text[:10]).isoformat()


def parse_sse_etf(payload, date):
    rows = payload.get("result", [])
    found = {r["SEC_CODE"]: numeric(r["TOT_VOL"], positive=True) / 10000
             for r in rows if r.get("SEC_CODE") in ETF_NAMES and r["SEC_CODE"] != "159919"
             and iso_date(r.get("STAT_DATE")) == date}
    if len(found) != len(ETF_NAMES) - 1:
        raise ValueError("SSE ETF date/instrument coverage incomplete")
    return found  # 万份 -> 亿份


def parse_szse_etf(payload, date):
    table = payload[0]
    unit = table["metadata"]["cols"]["current_size"]
    if "万份" not in unit:
        raise ValueError("SZSE ETF unit changed")
    row = next((r for r in table["data"] if r.get("fund_code") == "159919"
                and iso_date(r.get("size_date")) == date), None)
    if not row:
        raise ValueError("SZSE ETF date/instrument missing")
    return {"159919": numeric(row["current_size"], positive=True) / 10000}


def parse_sse_margin(payload):
    result = {}
    for row in payload.get("result", []):
        date = iso_date(row["opDate"])
        result[date] = {"balance": numeric(row["rzye"], positive=True) / 1e8,
                        "buy": numeric(row["rzmre"]) / 1e8}
    if not result:
        raise ValueError("SSE margin calendar empty")
    return result


def parse_szse_margin(payload, date):
    table = payload[0]
    if date not in str(table["metadata"].get("subname", "")):
        raise ValueError("SZSE margin returned a different date")
    cols = table["metadata"].get("cols", {})
    if "亿元" not in str(cols.get("jrrzye", "")):
        raise ValueError("SZSE margin unit changed")
    row = table["data"][0]
    return {"balance": numeric(row["jrrzye"], positive=True), "buy": numeric(row["jrrzmr"])}


def parse_cap(payload, date):
    row = next((r for r in payload.get("result", []) if str(r.get("PRODUCT_CODE")) == "17"
                and iso_date(r.get("TRADE_DATE")) == date), None)
    if not row:
        raise ValueError("SSE stock total missing for requested date")
    return {"total": numeric(row["TOTAL_VALUE"], positive=True),
            "float": numeric(row["NEGO_VALUE"], positive=True),
            "turnover": numeric(row["TRADE_AMT"])}  # 亿元, includes mainboard B


class PublicFundingClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "Mozilla/5.0"

    def get(self, url, params, referer):
        error = None
        for attempt in range(2):
            try:
                time.sleep(.25)
                response = self.session.get(url, params=params, headers={"Referer": referer}, timeout=18)
                response.raise_for_status()
                return json.loads(response.content)  # don't trust the response charset
            except (requests.RequestException, ValueError) as exc:
                error = exc
                if not attempt:
                    time.sleep(1)
        raise RuntimeError(f"Public source unavailable: {type(error).__name__}") from error

    def margin_calendar(self, start, end):
        return parse_sse_margin(self.get("https://query.sse.com.cn/marketdata/tradedata/queryMargin.do", {
            "isPagination": "true", "beginDate": start.replace("-", ""), "endDate": end.replace("-", ""),
            "tabType": "", "stockCode": "", "pageHelp.pageSize": 5000, "pageHelp.pageNo": 1,
        }, SSE))

    def day(self, source, date):
        if source == "etf_sh":
            return parse_sse_etf(self.get("https://query.sse.com.cn/commonQuery.do", {
                "isPagination": "true", "pageHelp.pageSize": 10000, "pageHelp.pageNo": 1,
                "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L", "STAT_DATE": date,
            }, SSE), date)
        if source == "etf_sz":
            return parse_szse_etf(self.get("https://www.szse.cn/api/report/ShowReport/data", {
                "SHOWTYPE": "JSON", "CATALOGID": "scsj_fund_jjgm", "TABKEY": "tab1",
                "txtStart": date, "txtEnd": date, "jjlb": "ETF", "txtDm": "159919",
            }, SOURCES[source]), date)
        if source == "margin_sz":
            return parse_szse_margin(self.get("https://www.szse.cn/api/report/ShowReport/data", {
                "SHOWTYPE": "JSON", "CATALOGID": "1837_xxpl", "txtDate": date, "tab1PAGENO": 1,
            }, SOURCES[source]), date)
        if source == "cap":
            return parse_cap(self.get("https://query.sse.com.cn/commonQuery.do", {
                "sqlId": "COMMON_SSE_SJ_GPSJ_CJGK_MRGK_C", "PRODUCT_CODE": "01,02,03,11,17",
                "type": "inParams", "SEARCH_DATE": date,
            }, SSE), date)
        raise ValueError(source)

    def nav(self, code, start, end):
        result = {}
        for page in range(1, 61):
            payload = self.get("https://api.fund.eastmoney.com/f10/lsjz", {
                "fundCode": code, "pageIndex": page, "pageSize": 200,
                "startDate": start, "endDate": end,
            }, SOURCES["nav"])
            if payload.get("ErrCode") != 0:
                raise ValueError("NAV source error")
            rows = payload.get("Data", {}).get("LSJZList", [])
            # The service caps pageSize at 20 even if 200 was requested.
            # Use its returned pagination contract, never the requested size.
            page_size = int(payload.get("PageSize") or len(rows) or 20)
            if int(payload.get("PageIndex", page)) != page:
                raise ValueError("NAV page index mismatch")
            for row in rows:
                date = iso_date(row["FSRQ"])
                if start <= date <= end:
                    result[date] = numeric(row["DWJZ"], positive=True)
            if page * page_size >= int(payload.get("TotalCount", 0)):
                return result
            if not rows:
                raise ValueError("NAV history truncated")
        raise ValueError("NAV pagination exceeded bounded history")


def derive_observations(raw):
    """All dates are actual SSE trading dates; holes never become multi-day flows."""
    dates = sorted(raw.get("margin_sh", {}))
    values, specs = defaultdict(dict), {}

    def put(metric, date, value, label, unit="亿元", quality="derived", source="沪深交易所"):
        values[metric][date] = value
        specs[metric] = {"label": label, "unit": unit, "quality": quality, "source": source}

    for index, date in enumerate(dates):
        put("trading_day", date, 1, "有效交易日", "", "official", "上海证券交易所融资交易日期")
        previous = dates[index - 1] if index else None
        sh, sz = raw["margin_sh"][date], raw.get("margin_sz", {}).get(date)
        if sz:
            put("margin_balance", date, sh["balance"] + sz["balance"], "沪深融资余额")
            put("margin_buy", date, sh["buy"] + sz["buy"], "沪深融资买入额")
            if previous in values["margin_balance"]:
                put("margin_net", date, values["margin_balance"][date] - values["margin_balance"][previous], "融资日增减")
        cap = raw.get("cap", {}).get(date)
        if cap:
            for key, label in [("total", "沪市总市值"), ("float", "沪市流通市值"), ("turnover", "沪市成交额")]:
                put(f"sse_{key}", date, cap[key], label, quality="official", source="上海证券交易所 · 股票合计（含B股折算）")
            put("sse_activity", date, cap["turnover"] / cap["float"] * 100, "成交额 / 流通市值", "%", source="上交所日度统计计算；非资金净流入")
        shares = {**raw.get("etf_sh", {}).get(date, {}), **raw.get("etf_sz", {}).get(date, {})}
        for code, share in shares.items():
            put(f"etf_{code}_shares", date, share, f"{ETF_NAMES[code]}份额", "亿份", "official", "沪深交易所 · ETF份额")
            nav = raw.get(f"nav_{code}", {}).get(date)
            prior = values[f"etf_{code}_shares"].get(previous)
            if nav:
                put(f"etf_{code}_aum", date, share * nav, f"{ETF_NAMES[code]}规模估算", quality="estimated", source="交易所份额 × 天天基金同日单位净值")
            if prior is not None:
                change = share - prior
                # A large, genuine creation is exactly what users want to see.
                # Flag for corporate-action review; never delete it merely for size.
                put(f"etf_{code}_share_alert", date, int(abs(change / prior) > .3), "份额变化待核验", "", source="份额日变化超过30%仅提示核对拆分等公告，不判定异常或买方")
                put(f"etf_{code}_net_shares", date, change, "份额日增减", "亿份")
                if nav:
                    put(f"etf_{code}_flow", date, change * nav, "净申购估算", quality="estimated", source="交易所份额日增减 × 天天基金同日单位净值；未调整拆分，非买方身份")
        for suffix, label in [("flow", "8只宽基净申购估算"), ("aum", "8只宽基规模估算")]:
            members = [values[f"etf_{code}_{suffix}"].get(date) for code in ETF_NAMES]
            if all(value is not None for value in members):
                put(f"basket_{suffix}", date, sum(members), label, quality="estimated", source="固定8只宽基样本，同日齐全才合计；非全市场/国家队资金")
        alerts = [values[f"etf_{code}_share_alert"].get(date) for code in ETF_NAMES]
        if all(value is not None for value in alerts):
            put("basket_share_alert", date, sum(alerts), "份额大变动待核验只数", "只", source="仅为拆分/合并等公告核对提示，不识别国家队")

    for base in ["margin_net", "basket_flow", *[f"etf_{code}_flow" for code in ETF_NAMES]]:
        for window in (5, 20):
            for index in range(window - 1, len(dates)):
                sample = [values[base].get(date) for date in dates[index - window + 1:index + 1]]
                if all(value is not None for value in sample):
                    spec = specs[base]
                    put(f"{base}_{window}d", dates[index], sum(sample), f"{window}日累计", quality=spec["quality"], source=spec["source"])
    return {key: value for key, value in values.items() if value}, specs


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

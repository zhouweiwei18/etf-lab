"""实时行情入口。故障隔离在预测、结算及写入缓存之前完成。"""
from datetime import date, datetime
import json
import math
from pathlib import Path
from urllib.parse import quote

from . import market_data as market
from .sessions import EARLY_US, HOLIDAYS, expected_day, is_session
from .tracker import (DEFAULT_RECORDS_PATH, DEFAULT_V2_RECORDS_PATH,
                      DEFAULT_VOL_RISK_RECORDS_PATH, load_records)


def frozen_days() -> dict[str, str]:
    days = {}
    for path in (DEFAULT_RECORDS_PATH, DEFAULT_V2_RECORDS_PATH, DEFAULT_VOL_RISK_RECORDS_PATH):
        for row in load_records(path):
            if row["source"] in ("quant", "volrisk"):
                sym = row["symbol"]
                days[sym] = max(days.get(sym, ""), row["base_day"])
    return days


def yahoo_rows(spec: market.AssetSpec, now: datetime, host: str) -> list[dict]:
    code = quote(spec.source_code, safe="")
    raw = market._http_get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{code}?range=10y&interval=1d")
    rows = market.parse_yahoo_chart_json(raw, now_utc=now, is_24h=spec.source_code in ("CNY=X", "GC=F"))
    day = expected_day(spec, now)
    # 半日市仅接受交易所收盘后打点的指数快照，不提前放行盘中 K 线或期货、外汇。
    if spec.asset_type == "us_index" and day in EARLY_US and rows and rows[-1]["day"] < day:
        meta = json.loads(raw)["chart"]["result"][0]["meta"]
        stamp = datetime.fromtimestamp(meta["regularMarketTime"], market.NEW_YORK)
        if stamp.date().isoformat() == day and stamp.hour >= 13 and stamp <= now:
            price = float(meta["regularMarketPrice"])
            rows.append(dict(day=day, open=price, close=price, adjusted_close=price,
                             high=max(meta.get("regularMarketDayHigh") or price, price),
                             low=min(meta.get("regularMarketDayLow") or price, price),
                             volume=meta.get("regularMarketVolume")))
    return rows


def refresh_one(spec: market.AssetSpec, now: datetime, floor: str, cache_dir: Path) -> list[dict]:
    due = max(expected_day(spec, now), floor)
    reason = "无有效日线"
    for host in ("query1", "query2"):
        try:
            if spec.market == "US":
                rows = yahoo_rows(spec, now, host)
            else:
                fetch = {"cn_index": market.fetch_cn_index_rows, "cn_etf": market.fetch_cn_etf_rows,
                         "cn_fund": market.fetch_cn_fund_rows}[spec.asset_type]
                rows = fetch(spec, now_utc=now)
            if not rows or any(not math.isfinite(r["adjusted_close"]) or r["adjusted_close"] <= 0
                               or not math.isfinite(r["close"]) or r["close"] <= 0 for r in rows):
                reason = "价格无效"
                continue
            if any(a["day"] >= b["day"] for a, b in zip(rows, rows[1:])):
                reason = "行情乱序"
                continue
            latest = rows[-1]["day"]
            if spec.asset_type != "macro" and not is_session(spec.market, date.fromisoformat(latest)):
                reason = f"最新行情落在休市日 {latest}"
                continue
            if latest >= due and floor and not any(r["day"] == floor for r in rows):
                reason = f"行情缺少已冻结日 {floor}，疑似回退或截断"
                continue
            if latest < due:
                reason = f"行情滞后或回退，实际 {latest}，应至少到 {due}"
                continue
        except (market.MarketDataError, ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
            reason = type(exc).__name__
            continue
        cache_dir.mkdir(parents=True, exist_ok=True)
        payload = dict(symbol=spec.symbol, name=spec.name, asset_type=spec.asset_type,
                       market=spec.market, count=len(rows), start=rows[0]["day"], end=latest, rows=rows)
        path = cache_dir / f"{spec.symbol}.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        tmp.replace(path)
        if host == "query2":
            print(f"::warning::{spec.symbol} 首次行情异常，重试已恢复至 {latest}")
        return rows
    raise market.MarketDataError(f"{spec.symbol} {reason}")


def dependencies(spec: market.AssetSpec) -> set[str]:
    required = {spec.symbol, "MACRO.VIX", "MACRO.USDCNY", "MACRO.VIX3M", "MACRO.HYG", "MACRO.IEF"}
    if spec.market == "CN":
        required.update({"CN.000001", "CN.000300", "CN.399006", spec.ext_lead_symbol or "US.SPX"})
    else:
        required.add("MACRO.TNX")
    return required


def refresh_live(now: datetime | None = None, cache_dir: Path = market.DEFAULT_CACHE_DIR):
    """返回可更新标的、行情及是否只完成部分更新。"""
    now = now or datetime.now(market.SHANGHAI)
    targets = market.load_watchlist_specs()
    specs = {s.symbol: s for s in (*market.BACKGROUND_CONTEXT_SPECS, *targets)}
    floors = frozen_days()
    data = {}
    for key, holidays in HOLIDAYS.items():
        if now.year not in holidays or (now.month == 12 and now.year + 1 not in holidays):
            print(f"::warning::{key} 请更新交易日历，未覆盖年份仅按周末处理")
    for sym, spec in specs.items():
        try:
            data[sym] = refresh_one(spec, now, floors.get(sym, ""), cache_dir)
        except market.MarketDataError as exc:
            print(f"::warning::{exc}")
    ready = []
    for spec in targets:
        missing = dependencies(spec) - data.keys()
        if missing:
            print(f"::warning::{spec.symbol} 暂停更新，缺少 {', '.join(sorted(missing))}")
        else:
            ready.append(spec)
    if not ready:
        raise market.MarketDataError("所有标的均缺少可靠行情，停止更新")
    return tuple(ready), data, len(ready) != len(targets)

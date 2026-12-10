"""免费公开 ETF 行情适配（腾讯/新浪）与研究快照一键同步。仅用于个人研究与演练。"""
import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date, datetime, time as wall_time, timedelta
from decimal import Decimal
from pathlib import Path

from .domain import FIVE_MINUTES, SHANGHAI, price_tick, trade_windows, window_starts
from .snapshots_service import import_snapshot_bytes

PUBLIC_SOURCE_LABEL = "公开免费行情（腾讯/新浪 · 仅个人研究）"

VERIFIED_CASH_EVENTS: dict[str, tuple[dict, ...]] = {
    "SH.510300": (
        {
            "id": "510300-20260112",
            "security": "SH.510300",
            "per_share": "0.123",
            "registered_day": "2026-01-16",
            "ex_day": "2026-01-19",
            "paid_day": "2026-01-27",
            "source": "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-01-12/510300_20260112_VTCZ.pdf",
            "builtin": True,
        },
    ),
}

DEFAULT_WATCHLIST = [
    ("SH.510300", "沪深300ETF"),
    ("SZ.159934", "黄金ETF"),
    ("SH.510500", "中证500ETF"),
    ("SZ.159915", "创业板ETF"),
    ("SH.510880", "红利ETF"),
    ("SH.513100", "纳指ETF"),
]

_CACHE_LOCK = threading.Lock()
_QUOTE_CACHE: dict[str, tuple[float, dict]] = {}
_KLINE_CACHE: dict[tuple[str, int], tuple[float, list[dict]]] = {}
_INTRADAY_CACHE: dict[str, tuple[float, dict]] = {}

QUOTE_TTL_SECONDS = 5.0
INTRADAY_TTL_SECONDS = 10.0
KLINE_TTL_SECONDS = 300.0


class PublicMarketError(RuntimeError):
    """公开行情接口请求或解析失败。"""


def clear_market_cache():
    with _CACHE_LOCK:
        _QUOTE_CACHE.clear()
        _KLINE_CACHE.clear()
        _INTRADAY_CACHE.clear()


def normalize_symbol(raw: str) -> str:
    text = raw.strip().upper()
    if re.fullmatch(r"(SH|SZ)\.\d{6}", text):
        return text
    match = re.fullmatch(r"(SH|SZ)?(\d{6})", text)
    if not match:
        raise ValueError("请输入 6 位 ETF 代码，例如 510300、SH.510300 或 SZ.159934")
    prefix, digits = match.groups()
    if prefix:
        return f"{prefix}.{digits}"
    if digits.startswith(("5", "6")):
        return f"SH.{digits}"
    if digits.startswith(("0", "1", "3")):
        return f"SZ.{digits}"
    raise ValueError(f"无法识别交易所前缀的标的：{raw}")


def to_tencent_code(symbol: str) -> str:
    norm = normalize_symbol(symbol)
    exchange, code = norm.split(".")
    return f"{exchange.lower()}{code}"


def _http_get(url: str, *, encoding: str = "utf-8", timeout: float = 8.0) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
            "Accept": "*/*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode(encoding, errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise PublicMarketError(f"公开行情网络请求失败：{exc}") from exc


def _to_float(raw: str, default: float | None = None) -> float | None:
    text = raw.strip()
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def _format_quote_time(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 14:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]} {digits[8:10]}:{digits[10:12]}:{digits[12:14]}"
    return raw.strip()


def fetch_realtime_quotes(symbols: list[str], *, timeout: float = 8.0, bypass_cache: bool = False) -> dict[str, dict]:
    if not symbols:
        return {}
    normalized = [normalize_symbol(s) for s in symbols]
    now_mono = time.monotonic()
    result: dict[str, dict] = {}
    missing: list[str] = []

    if not bypass_cache:
        with _CACHE_LOCK:
            for sym in normalized:
                cached = _QUOTE_CACHE.get(sym)
                if cached and (now_mono - cached[0]) <= QUOTE_TTL_SECONDS:
                    result[sym] = cached[1]
                else:
                    missing.append(sym)
    else:
        missing = normalized

    if not missing:
        return result

    codes = ",".join(to_tencent_code(sym) for sym in missing)
    body = _http_get(f"https://qt.gtimg.cn/q={codes}", encoding="gbk", timeout=timeout)
    code_to_symbol = {to_tencent_code(sym): sym for sym in missing}

    for line in body.splitlines():
        if '="' not in line:
            continue
        left, right = line.split('="', 1)
        t_code = left.strip().removeprefix("v_")
        sym = code_to_symbol.get(t_code)
        if not sym:
            continue
        parts = right.rstrip('";').split("~")
        if len(parts) < 38:
            continue
        price = _to_float(parts[3])
        prev_close = _to_float(parts[4])
        if price is None or price <= 0:
            continue
        quote = {
            "symbol": sym,
            "name": parts[1].strip() or sym,
            "code": parts[2].strip(),
            "price": price,
            "prev_close": prev_close or price,
            "open": _to_float(parts[5], price),
            "volume_lots": int(_to_float(parts[6], 0) or 0),
            "quote_time": _format_quote_time(parts[30]),
            "change": _to_float(parts[31], 0.0),
            "change_pct": _to_float(parts[32], 0.0),
            "high": _to_float(parts[33], price),
            "low": _to_float(parts[34], price),
            "amount_wan": _to_float(parts[37], 0.0),
            "upper_limit": _to_float(parts[47]) if len(parts) > 47 else None,
            "lower_limit": _to_float(parts[48]) if len(parts) > 48 else None,
            "source": PUBLIC_SOURCE_LABEL,
        }
        result[sym] = quote
        with _CACHE_LOCK:
            _QUOTE_CACHE[sym] = (now_mono, quote)

    return result


def fetch_intraday_minute(symbol: str, *, timeout: float = 8.0, bypass_cache: bool = False) -> dict:
    norm = normalize_symbol(symbol)
    t_code = to_tencent_code(norm)
    now_mono = time.monotonic()
    if not bypass_cache:
        with _CACHE_LOCK:
            cached = _INTRADAY_CACHE.get(norm)
            if cached and (now_mono - cached[0]) <= INTRADAY_TTL_SECONDS:
                return cached[1]

    raw = _http_get(f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={t_code}", timeout=timeout)
    try:
        payload = json.loads(raw)
        data_node = payload["data"][t_code]["data"]
        trade_date = str(data_node.get("date") or "")
        rows = data_node.get("data") or []
    except (ValueError, KeyError, TypeError) as exc:
        raise PublicMarketError(f"分时数据解析失败：{exc}") from exc

    points = []
    prev_cum_vol = 0
    for item in rows:
        tokens = str(item).split()
        if len(tokens) < 3:
            continue
        hhmm = tokens[0]
        price = _to_float(tokens[1])
        cum_vol = int(_to_float(tokens[2], 0) or 0)
        amount = _to_float(tokens[3], 0.0) if len(tokens) > 3 else 0.0
        if price is None or price <= 0 or len(hhmm) != 4:
            continue
        bar_vol = max(0, cum_vol - prev_cum_vol)
        prev_cum_vol = cum_vol
        points.append({
            "time": f"{hhmm[:2]}:{hhmm[2:]}",
            "price": price,
            "volume_lots": bar_vol,
            "cumulative_volume_lots": cum_vol,
            "amount": amount,
        })

    formatted_date = (
        f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:8]}"
        if len(trade_date) == 8 else trade_date
    )
    res = {"symbol": norm, "date": formatted_date, "points": points}
    with _CACHE_LOCK:
        _INTRADAY_CACHE[norm] = (now_mono, res)
    return res


def _parse_tencent_kline_rows(raw_rows: list) -> dict[str, dict]:
    parsed: dict[str, dict] = {}
    for row in raw_rows:
        if not isinstance(row, list) or len(row) < 6:
            continue
        day = str(row[0]).strip()
        op = _to_float(str(row[1]))
        cl = _to_float(str(row[2]))
        hi = _to_float(str(row[3]))
        lo = _to_float(str(row[4]))
        vol = _to_float(str(row[5]), 0.0)
        if not day or op is None or cl is None or hi is None or lo is None:
            continue
        if min(op, cl, hi, lo) <= 0:
            continue
        parsed[day] = {
            "day": day,
            "open": op,
            "close": cl,
            "high": hi,
            "low": lo,
            "volume": vol or 0.0,
        }
    return parsed


def fetch_daily_klines(symbol: str, *, count: int = 360, timeout: float = 10.0, bypass_cache: bool = False) -> list[dict]:
    norm = normalize_symbol(symbol)
    t_code = to_tencent_code(norm)
    now_mono = time.monotonic()
    if not bypass_cache:
        with _CACHE_LOCK:
            cached = _KLINE_CACHE.get((norm, count))
            if cached and (now_mono - cached[0]) <= KLINE_TTL_SECONDS:
                return cached[1]

    raw_unadj = _http_get(
        f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={t_code},day,,,{count},",
        timeout=timeout,
    )
    raw_qfq = _http_get(
        f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={t_code},day,,,{count},qfq",
        timeout=timeout,
    )
    try:
        unadj_node = json.loads(raw_unadj)["data"][t_code]
        qfq_node = json.loads(raw_qfq)["data"][t_code]
        unadj_rows = _parse_tencent_kline_rows(unadj_node.get("day") or [])
        qfq_rows = _parse_tencent_kline_rows(qfq_node.get("qfqday") or [])
    except (ValueError, KeyError, TypeError) as exc:
        raise PublicMarketError(f"历史日线解析失败：{exc}") from exc

    if not unadj_rows:
        raise PublicMarketError(f"{norm} 未返回有效的原始日线数据")
    if not qfq_rows:
        raise PublicMarketError(f"{norm} 缺少前复权日线数据，已中止以防退化为原始价格")
    common_days = sorted(set(unadj_rows) & set(qfq_rows))
    if not common_days or len(common_days) < len(unadj_rows):
        raise PublicMarketError(f"{norm} 前复权日线与原始日线日期不一致，已中止以防退化为原始价格")

    closes_qfq: list[float] = []
    merged: list[dict] = []
    for day in common_days:
        u = unadj_rows[day]
        q = qfq_rows[day]
        closes_qfq.append(q["close"])
        idx = len(closes_qfq) - 1
        ma20 = round(sum(closes_qfq[idx - 19:idx + 1]) / 20, 4) if idx >= 19 else None
        ma60 = round(sum(closes_qfq[idx - 59:idx + 1]) / 60, 4) if idx >= 59 else None
        ma120 = round(sum(closes_qfq[idx - 119:idx + 1]) / 120, 4) if idx >= 119 else None
        merged.append({
            "day": day,
            "open": round(u["open"], 4),
            "close": round(u["close"], 4),
            "high": round(u["high"], 4),
            "low": round(u["low"], 4),
            "adjusted_open": round(q["open"], 4),
            "adjusted_close": round(q["close"], 4),
            "adjusted_high": round(q["high"], 4),
            "adjusted_low": round(q["low"], 4),
            "volume": u["volume"],
            "ma20": ma20,
            "ma60": ma60,
            "ma120": ma120,
        })

    with _CACHE_LOCK:
        _KLINE_CACHE[(norm, count)] = (now_mono, merged)
    return merged


def fetch_sina_5m(symbol: str, *, datalen: int = 192, timeout: float = 10.0) -> dict[str, list[dict]]:
    t_code = to_tencent_code(symbol)
    url = (
        "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20sample=/"
        f"CN_MarketDataService.getKLineData?symbol={t_code}&scale=5&ma=no&datalen={datalen}"
    )
    raw = _http_get(url, timeout=timeout)
    try:
        start_idx = raw.index("([") + 1
        end_idx = raw.rindex("])") + 1
        rows = json.loads(raw[start_idx:end_idx])
    except (ValueError, IndexError) as exc:
        raise PublicMarketError(f"新浪 5 分钟行情解析失败：{exc}") from exc

    by_day: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        day_time = str(row.get("day", "")).strip()
        if len(day_time) < 16:
            continue
        by_day[day_time[:10]].append(row)
    return dict(by_day)


def _fmt_price(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.001'))}"


def fetch_cash_events(symbol: str) -> list[dict]:
    """返回已核验的公开分红公告记录（含上交所 510300 现金分红公告）。"""
    norm = normalize_symbol(symbol)
    return [dict(item) for item in VERIFIED_CASH_EVENTS.get(norm, ())]


def sync_public_snapshot(
    snapshots_dir: Path,
    *,
    days: int = 260,
    include_minutes: bool = True,
    now: datetime | None = None,
    calendar: list[str] | None = None,
    cash_events_by_symbol: dict[str, list[dict]] | None = None,
) -> dict:
    """拉取 SH.510300 与 SZ.159934 公开历史行情并落盘校验为标准研究快照。"""
    current_now = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    sh_klines = fetch_daily_klines("SH.510300", count=max(days + 20, 300), bypass_cache=True)
    sz_klines = fetch_daily_klines("SZ.159934", count=max(days + 20, 300), bypass_cache=True)

    sh_map = {row["day"]: row for row in sh_klines}
    sz_map = {row["day"]: row for row in sz_klines}

    # 避开 SZ.159934 于 2025-09-19 的历史份额合并事件；使用独立日历或双标的并集以保留单标的缺失日
    if calendar is not None:
        all_days = sorted({d for d in calendar if d > "2025-09-19"})
    else:
        all_days = sorted(d for d in (set(sh_map) | set(sz_map)) if d > "2025-09-19")
    today_iso = current_now.date().isoformat()
    # 当日收盘固定于 17:00 可用；同步时刻早于 17:00 时不将未来可观测收盘写入快照
    if all_days and all_days[-1] == today_iso and current_now.time() < wall_time(17, 0):
        all_days = all_days[:-1]

    if len(all_days) < 2:
        raise PublicMarketError("有效历史交易日不足 2 个，无法生成可用研究快照")

    selected_days = all_days[-days:]

    minute_bars_by_sym: dict[str, dict[str, list[dict]]] = {"SH.510300": {}, "SZ.159934": {}}
    if include_minutes:
        for sym in ("SH.510300", "SZ.159934"):
            try:
                minute_bars_by_sym[sym] = fetch_sina_5m(sym, datalen=240)
            except PublicMarketError:
                minute_bars_by_sym[sym] = {}

    explicit_events = cash_events_by_symbol is not None
    raw_dividends: dict[str, list[dict]] = {}
    for sym in ("SH.510300", "SZ.159934"):
        if explicit_events:
            entries = cash_events_by_symbol.get(sym, [])
        else:
            entries = fetch_cash_events(sym)
        deduped: dict[str, dict] = {}
        for ev in entries:
            deduped[str(ev["id"])] = dict(ev)
        raw_dividends[sym] = list(deduped.values())

    # 过滤掉与行情复权序列完全无除权对应的内置默认分红（如纯合成测试数据）
    active_dividends: dict[str, list[dict]] = {"SH.510300": [], "SZ.159934": []}
    for sym, day_map in (("SH.510300", sh_map), ("SZ.159934", sz_map)):
        ordered_sym_days = sorted(day_map)
        prev_for_sym = {
            ordered_sym_days[i]: ordered_sym_days[i - 1]
            for i in range(1, len(ordered_sym_days))
        }
        for ev in raw_dividends[sym]:
            ex_day = ev.get("ex_day")
            if (not explicit_events and ev.get("builtin") and ex_day in day_map and ex_day in prev_for_sym):
                cur_row = day_map[ex_day]
                prv_row = day_map[prev_for_sym[ex_day]]
                u_ratio = Decimal(str(cur_row["close"])) / Decimal(str(prv_row["close"]))
                q_ratio = Decimal(str(cur_row["adjusted_close"])) / Decimal(str(prv_row["adjusted_close"]))
                if abs(u_ratio / q_ratio - 1) <= Decimal("0.001"):
                    continue
            active_dividends[sym].append(ev)

    ex_div_by_sym_day: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    events_by_day: dict[str, list[dict]] = defaultdict(list)
    for sym, events in active_dividends.items():
        for ev in events:
            per_share = Decimal(str(ev["per_share"]))
            ex_day = ev["ex_day"]
            ex_div_by_sym_day[(sym, ex_day)] += per_share
            stage_specs = (
                ("registered", ev.get("registered_day"), "15:30:00"),
                ("receivable", ex_day, "09:00:00"),
                ("paid", ev.get("paid_day"), "15:30:00"),
            )
            for stage, st_day, default_hms in stage_specs:
                if not st_day:
                    continue
                eff_key = f"{stage}_effective"
                eff_str = ev.get(eff_key) or f"{st_day}T{default_hms}+08:00"
                eff_dt = datetime.fromisoformat(eff_str)
                if eff_dt <= current_now:
                    events_by_day[st_day].append({
                        "id": str(ev["id"]),
                        "security": sym,
                        "stage": stage,
                        "per_share": str(per_share),
                        "effective": eff_str,
                        "verified": True,
                        "source": ev.get("source") or PUBLIC_SOURCE_LABEL,
                    })

    tick = Decimal("0.001")
    sessions = []
    unsupported_actions: set[str] = set()
    last_row_by_sym: dict[str, dict] = {}
    for sym, day_map in (("SH.510300", sh_map), ("SZ.159934", sz_map)):
        prior_days = [d for d in sorted(day_map) if d < selected_days[0]]
        if prior_days:
            last_row_by_sym[sym] = day_map[prior_days[-1]]

    for day_str in selected_days:
        day_obj = date.fromisoformat(day_str)
        valid_starts = {
            slot
            for _, w_start, w_end in trade_windows(day_obj)
            for slot in window_starts(w_start, w_end)
        }
        market_entry = {}
        for sym, day_map in (("SH.510300", sh_map), ("SZ.159934", sz_map)):
            row = day_map.get(day_str)
            if row is None:
                continue
            prev_row = last_row_by_sym.get(sym)
            ex_div = ex_div_by_sym_day.get((sym, day_str), Decimal("0"))
            if prev_row is not None:
                prev_cl = Decimal(str(prev_row["close"]))
                prev_adj = Decimal(str(prev_row["adjusted_close"]))
                cur_cl = Decimal(str(row["close"]))
                cur_adj = Decimal(str(row["adjusted_close"]))
                if prev_cl > 0 and prev_adj > 0 and cur_adj > 0:
                    unadj_ratio = (cur_cl + ex_div) / prev_cl
                    qfq_ratio = cur_adj / prev_adj
                    if abs(unadj_ratio / qfq_ratio - 1) > Decimal("0.003"):
                        unsupported_actions.add(day_str)
                ref = price_tick(max(tick, prev_cl - ex_div), tick, False)
            else:
                ref = price_tick(Decimal(str(row["close"])), tick, False)

            op = price_tick(Decimal(str(row["open"])), tick, False)
            cl = price_tick(Decimal(str(row["close"])), tick, False)
            adj = Decimal(str(row["adjusted_close"]))

            # 盘前涨跌停价限严格仅由盘前参考价计算，不得混入当日事后高低价或分钟极值
            lower = price_tick(ref * Decimal("0.90"), tick, False)
            upper = price_tick(ref * Decimal("1.10"), tick, True)

            open_avail_dt = datetime.combine(day_obj, wall_time(9, 25), SHANGHAI)
            close_avail_dt = datetime.combine(day_obj, wall_time(17, 0), SHANGHAI)

            eligible_minutes = []
            for m_row in minute_bars_by_sym[sym].get(day_str, []):
                try:
                    end_dt = datetime.strptime(m_row["day"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=SHANGHAI)
                    start_dt = end_dt - FIVE_MINUTES
                    avail_dt = end_dt + timedelta(seconds=5)
                    if start_dt not in valid_starts or avail_dt > current_now:
                        continue
                    m_lo = price_tick(Decimal(str(m_row["low"])), tick, False)
                    m_hi = price_tick(Decimal(str(m_row["high"])), tick, True)
                    m_cl = price_tick(Decimal(str(m_row["close"])), tick, False)
                    m_vol = int(float(m_row["volume"]))
                    if m_vol <= 0 or not (lower <= m_lo <= m_cl <= m_hi <= upper):
                        continue
                    eligible_minutes.append({
                        "end": end_dt.isoformat(),
                        "available": avail_dt.isoformat(),
                        "available_inferred": True,
                        "low": _fmt_price(m_lo),
                        "high": _fmt_price(m_hi),
                        "close": _fmt_price(m_cl),
                        "volume": m_vol,
                        "status_known": True,
                        "complete": True,
                        "halted": False,
                        "revision": "public-sina-5m",
                    })
                except (ValueError, KeyError, ArithmeticError):
                    continue

            item = {
                "open": _fmt_price(op),
                "reference": _fmt_price(ref),
                "lower": _fmt_price(lower),
                "upper": _fmt_price(upper),
                "close": _fmt_price(cl),
                "adjusted": str(adj),
                "verified": close_avail_dt <= current_now,
                "open_verified": open_avail_dt <= current_now,
                "open_available": open_avail_dt.isoformat(),
                "tradable": True,
                "available": close_avail_dt.isoformat(),
            }
            if eligible_minutes:
                item["reference_verified"] = True
                item["minutes"] = eligible_minutes
            market_entry[sym] = item
            last_row_by_sym[sym] = row

        session_verified = all(
            sym in market_entry and market_entry[sym].get("verified") is True
            for sym in ("SH.510300", "SZ.159934")
        )
        sessions.append({
            "day": day_str,
            "verified": session_verified,
            "market": market_entry,
            "cash_events": events_by_day.get(day_str, []),
        })

    rule_start = selected_days[0]
    rule_end = selected_days[-1]
    snapshot_obj = {
        "calendar_source": PUBLIC_SOURCE_LABEL,
        "source": PUBLIC_SOURCE_LABEL,
        "cutoff": current_now.isoformat(timespec="seconds"),
        "listed": {
            "SH.510300": "2012-05-28",
            "SZ.159934": "2013-12-16",
        },
        "rules": {
            "SH.510300": [{
                "version": "sse-etf-public-2026",
                "start": rule_start,
                "end": rule_end,
                "source": "公开规则近似口径",
                "same_day_sell": False,
                "lot": 100,
                "tick": "0.001",
                "fee_bps": 3,
                "min_fee": 500,
            }],
            "SZ.159934": [{
                "version": "szse-gold-etf-public-2026",
                "start": rule_start,
                "end": rule_end,
                "source": "公开规则近似口径",
                "same_day_sell": True,
                "lot": 100,
                "tick": "0.001",
                "fee_bps": 3,
                "min_fee": 500,
            }],
        },
        "unsupported_actions": sorted(unsupported_actions),
        "sessions": sessions,
    }

    raw_bytes = json.dumps(snapshot_obj, ensure_ascii=False, indent=2).encode("utf-8")
    suggested_name = f"public-etf-{selected_days[0]}-{selected_days[-1]}.json"
    return import_snapshot_bytes(snapshots_dir, suggested_name, raw_bytes)


def ensure_default_watchlist(ledger):
    if not ledger.path.is_file():
        return
    with ledger.transaction() as db:
        seeded = db.execute("SELECT value FROM app_meta WHERE key='watchlist_seeded'").fetchone()
        if seeded:
            return
        existing = db.execute("SELECT COUNT(*) FROM watchlist").fetchone()[0]
        if existing == 0:
            for idx, (sym, name) in enumerate(DEFAULT_WATCHLIST):
                db.execute(
                    "INSERT OR IGNORE INTO watchlist(symbol, name, sort_order) VALUES(?,?,?)",
                    (sym, name, idx),
                )
        db.execute("INSERT OR REPLACE INTO app_meta(key, value) VALUES('watchlist_seeded', '1')")


def list_watchlist(ledger) -> list[dict]:
    ensure_default_watchlist(ledger)
    if not ledger.path.is_file():
        return [{"symbol": sym, "name": name, "sort_order": idx} for idx, (sym, name) in enumerate(DEFAULT_WATCHLIST)]
    return ledger.rows("SELECT symbol, name, added_at, sort_order FROM watchlist ORDER BY sort_order, symbol")


def add_watchlist_symbol(ledger, raw_symbol: str, custom_name: str | None = None) -> dict:
    symbol = normalize_symbol(raw_symbol)
    name = (custom_name or "").strip()
    if not name:
        quotes = fetch_realtime_quotes([symbol], bypass_cache=True)
        if symbol not in quotes:
            raise PublicMarketError(f"未查到标的 {symbol} 的实时行情，请核对 6 位 ETF 代码")
        name = quotes[symbol]["name"]
    ensure_default_watchlist(ledger)
    with ledger.transaction() as db:
        max_order = db.execute("SELECT COALESCE(MAX(sort_order), -1) FROM watchlist").fetchone()[0]
        db.execute(
            "INSERT INTO watchlist(symbol, name, sort_order) VALUES(?,?,?) "
            "ON CONFLICT(symbol) DO UPDATE SET name=excluded.name",
            (symbol, name, max_order + 1),
        )
    return {"symbol": symbol, "name": name}


def remove_watchlist_symbol(ledger, raw_symbol: str) -> bool:
    symbol = normalize_symbol(raw_symbol)
    ensure_default_watchlist(ledger)
    with ledger.transaction() as db:
        deleted = db.execute("DELETE FROM watchlist WHERE symbol=?", (symbol,)).rowcount
    return deleted > 0

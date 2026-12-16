"""四类资产（A股指数/美股指数/场内ETF/场外基金）与跨市场宏观历史数据源。"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
NEW_YORK = ZoneInfo("America/New_York")

DEFAULT_CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "forecast_hub_cache" / "raw"

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


@dataclass(frozen=True)
class AssetSpec:
    symbol: str
    name: str
    asset_type: str  # "cn_index" | "us_index" | "cn_etf" | "cn_fund" | "macro"
    market: str      # "CN" | "US"
    source_code: str
    ext_lead_symbol: str = "US.SPX"


DEFAULT_TARGET_SPECS: tuple[AssetSpec, ...] = (
    # A股核心指数 (5)
    AssetSpec("CN.000001", "上证指数", "cn_index", "CN", "sh000001"),
    AssetSpec("CN.000300", "沪深300", "cn_index", "CN", "sh000300"),
    AssetSpec("CN.000905", "中证500", "cn_index", "CN", "sh000905"),
    AssetSpec("CN.399006", "创业板指", "cn_index", "CN", "sz399006"),
    AssetSpec("CN.000688", "科创50", "cn_index", "CN", "sh000688"),
    # 美股核心指数 (3)
    AssetSpec("US.SPX", "标普500", "us_index", "US", "^GSPC"),
    AssetSpec("US.NDX", "纳斯达克100", "us_index", "US", "^NDX"),
    AssetSpec("US.DJI", "道琼斯工业", "us_index", "US", "^DJI"),
    # 场内代表性 ETF (3)
    AssetSpec("SH.510300", "沪深300ETF", "cn_etf", "CN", "sh510300"),
    AssetSpec("SH.510880", "红利ETF", "cn_etf", "CN", "sh510880"),
    AssetSpec("SZ.159934", "黄金ETF", "cn_etf", "CN", "sz159934", ext_lead_symbol="MACRO.GOLD"),
    # 场外公募基金 (3)
    AssetSpec("FUND.000961", "天弘沪深300ETF联接A", "cn_fund", "CN", "000961"),
    AssetSpec("FUND.110011", "易方达优质精选混合", "cn_fund", "CN", "110011"),
    AssetSpec("FUND.005827", "易方达蓝筹精选混合", "cn_fund", "CN", "005827"),
)

DEFAULT_MACRO_SPECS: tuple[AssetSpec, ...] = (
    AssetSpec("MACRO.VIX", "VIX恐慌指数", "macro", "US", "^VIX"),
    AssetSpec("MACRO.TNX", "10年美债收益率", "macro", "US", "^TNX"),
    AssetSpec("MACRO.USDCNY", "美元兑人民币", "macro", "US", "CNY=X"),
    AssetSpec("MACRO.GOLD", "COMEX黄金", "macro", "US", "GC=F"),
    AssetSpec("MACRO.HYG", "高收益债ETF", "macro", "US", "HYG"),
    AssetSpec("MACRO.IEF", "7-10年美债ETF", "macro", "US", "IEF"),
    AssetSpec("MACRO.VIX3M", "3个月VIX", "macro", "US", "^VIX3M"),
)

DEFAULT_WATCHLIST_PATH = Path(__file__).resolve().parent / "watchlist.json"

BACKGROUND_CONTEXT_SPECS: tuple[AssetSpec, ...] = (
    AssetSpec("CN.000001", "上证指数", "cn_index", "CN", "sh000001"),
    AssetSpec("CN.000300", "沪深300", "cn_index", "CN", "sh000300"),
    AssetSpec("CN.399006", "创业板指", "cn_index", "CN", "sz399006"),
    AssetSpec("US.SPX", "标普500", "us_index", "US", "^GSPC"),
    *DEFAULT_MACRO_SPECS,
)

ALL_DEFAULT_SPECS: dict[str, AssetSpec] = {
    spec.symbol: spec for spec in (
        *DEFAULT_TARGET_SPECS,
        *DEFAULT_MACRO_SPECS,
        AssetSpec("CN.000132", "上证100", "cn_index", "CN", "sh000132"),
        AssetSpec("SH.518880", "华安黄金ETF", "cn_etf", "CN", "sh518880", ext_lead_symbol="MACRO.GOLD"),
        AssetSpec("FUND.000216", "华安黄金ETF联接A", "cn_fund", "CN", "000216", ext_lead_symbol="MACRO.GOLD"),
    )
}


class MarketDataError(RuntimeError):
    """数据源拉取或解析异常。"""


def _http_get(url: str, *, timeout: float = 15.0, retries: int = 2, delay: float = 0.25) -> str:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        if attempt > 0 or delay > 0:
            time.sleep(delay * (attempt + 1))
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
    raise MarketDataError(f"请求失败 {url}: {last_exc}") from last_exc


def _to_float(val) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def _is_cn_bar_closed(day: str, now_utc: datetime) -> bool:
    now_sh = now_utc.astimezone(SHANGHAI)
    today_sh = now_sh.date().isoformat()
    if day < today_sh:
        return True
    if day > today_sh:
        return False
    return (now_sh.hour, now_sh.minute) >= (15, 5)


def _is_us_bar_closed(day: str, now_utc: datetime, tz_name: str = "America/New_York") -> bool:
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = NEW_YORK
    now_ex = now_utc.astimezone(tz)
    today_ex = now_ex.date().isoformat()
    if day < today_ex:
        return True
    if day > today_ex:
        return False
    return (now_ex.hour, now_ex.minute) >= (16, 10)


def parse_tencent_kline_rows(raw_rows: list) -> dict[str, dict]:
    parsed: dict[str, dict] = {}
    for row in raw_rows:
        if not isinstance(row, list) or len(row) < 6:
            continue
        day = str(row[0]).strip()
        op = _to_float(row[1])
        cl = _to_float(row[2])
        hi = _to_float(row[3])
        lo = _to_float(row[4])
        vol = _to_float(row[5])
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        if op is None or cl is None or hi is None or lo is None or min(op, cl, hi, lo) <= 0:
            continue
        parsed[day] = {
            "day": day,
            "open": op,
            "close": cl,
            "high": hi,
            "low": lo,
            "volume": vol if vol is not None and vol >= 0 else 0.0,
        }
    return parsed


def _fetch_tencent_paged(
    source_code: str,
    *,
    qfq: bool,
    max_pages: int = 5,
    page_size: int = 640,
) -> dict[str, dict]:
    suffix = "qfq" if qfq else ""
    field = "qfqday" if qfq else "day"
    merged: dict[str, dict] = {}
    end_date = ""
    for page in range(max_pages):
        urls = [
            f"https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param={source_code},day,,{end_date},{page_size},{suffix}",
            f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={source_code},day,,{end_date},{page_size},{suffix}",
        ]
        if not qfq:
            urls.append(
                f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={source_code},day,,{end_date},{page_size}"
            )
        raw = None
        last_exc: Exception | None = None
        for url in urls:
            try:
                raw = _http_get(url)
                break
            except MarketDataError as exc:
                last_exc = exc
        if raw is None:
            if page == 0:
                raise MarketDataError(f"腾讯行情接口全部不可用 {source_code}({field}): {last_exc}")
            break
        try:
            node = json.loads(raw)["data"][source_code]
            rows = parse_tencent_kline_rows(node.get(field) or [])
        except (ValueError, KeyError, TypeError) as exc:
            if page == 0:
                raise MarketDataError(f"腾讯行情解析失败 {source_code}({field}): {exc}") from exc
            break
        if not rows:
            break
        if not merged:
            merged = dict(rows)
        else:
            overlap = sorted(set(merged) & set(rows))
            if len(overlap) < 2:
                break
            ratios = [merged[d]["close"] / rows[d]["close"] for d in overlap if rows[d]["close"] > 0]
            if len(ratios) != len(overlap):
                break
            mean_ratio = sum(ratios) / len(ratios)
            if mean_ratio <= 0 or any(abs(r - mean_ratio) / mean_ratio > 1e-3 for r in ratios):
                # 前复权口径若在早期分页处发生断层，停止向更早翻页
                break
            if not qfq and abs(mean_ratio - 1.0) > 1e-4:
                break
            earliest_merged = min(merged)
            added = 0
            for d, row in rows.items():
                if d < earliest_merged:
                    merged[d] = {
                        "day": d,
                        "open": round(row["open"] * mean_ratio, 6),
                        "close": round(row["close"] * mean_ratio, 6),
                        "high": round(row["high"] * mean_ratio, 6),
                        "low": round(row["low"] * mean_ratio, 6),
                        "volume": row["volume"],
                    }
                    added += 1
            if added == 0:
                break
        if len(rows) < page_size - 5:
            break
        sorted_days = sorted(merged)
        if len(sorted_days) < 3:
            break
        end_date = sorted_days[2]
    return merged


def fetch_cn_index_rows(spec: AssetSpec, *, now_utc: datetime | None = None) -> list[dict]:
    now_utc = now_utc or datetime.now(SHANGHAI)
    unadj = _fetch_tencent_paged(spec.source_code, qfq=False, max_pages=5)
    if not unadj:
        raise MarketDataError(f"{spec.symbol} 未获取到日线数据")
    rows: list[dict] = []
    for day in sorted(unadj):
        if not _is_cn_bar_closed(day, now_utc):
            continue
        r = unadj[day]
        rows.append({
            "day": day,
            "open": r["open"],
            "close": r["close"],
            "adjusted_close": r["close"],
            "high": r["high"],
            "low": r["low"],
            "volume": r["volume"],
        })
    return rows


def reconstruct_multiplicative_etf_adj(rows: list[dict]) -> list[dict]:
    """将腾讯等差前复权（raw - cum_div）还原为等比前复权全收益序列，已为等比复权则原样保留。"""
    if len(rows) < 2:
        return rows
    same_off = sum(
        1 for a, b in zip(rows, rows[1:])
        if abs((a["close"] - a["adjusted_close"]) - (b["close"] - b["adjusted_close"])) <= 0.0021
    )
    same_rat = sum(
        1 for a, b in zip(rows, rows[1:])
        if a["adjusted_close"] > 0 and b["adjusted_close"] > 0
        and abs((a["adjusted_close"] / a["close"]) / (b["adjusted_close"] / b["close"]) - 1.0) <= 0.002
    )
    if same_rat > same_off:
        return rows
    n = len(rows)
    adj = [0.0] * n
    adj[-1] = rows[-1]["close"]
    for t in range(n - 1, 0, -1):
        u_prev, q_prev = rows[t - 1]["close"], rows[t - 1]["adjusted_close"]
        u_curr, q_curr = rows[t]["close"], rows[t]["adjusted_close"]
        div_t = (u_prev - q_prev) - (u_curr - q_curr)
        if abs(div_t) <= 0.0025:
            ret_t = u_curr / u_prev - 1.0
        else:
            ret_t = (u_curr + div_t) / u_prev - 1.0
        adj[t - 1] = adj[t] / max(0.2, 1.0 + ret_t)
    out: list[dict] = []
    for r, a in zip(rows, adj):
        scale = a / r["close"] if r["close"] > 0 else 1.0
        out.append({
            "day": r["day"],
            "open": round(r["open"] * scale, 6),
            "close": r["close"],
            "adjusted_close": round(a, 6),
            "high": round(r["high"] * scale, 6),
            "low": round(r["low"] * scale, 6),
            "volume": r["volume"],
        })
    return out


def fetch_cn_etf_rows(spec: AssetSpec, *, now_utc: datetime | None = None) -> list[dict]:
    now_utc = now_utc or datetime.now(SHANGHAI)
    unadj = _fetch_tencent_paged(spec.source_code, qfq=False, max_pages=5)
    qfq = _fetch_tencent_paged(spec.source_code, qfq=True, max_pages=5)
    common_days = sorted(set(unadj) & set(qfq))
    if not common_days:
        raise MarketDataError(f"{spec.symbol} 缺少有效的原始与前复权对齐日线")
    rows: list[dict] = []
    for day in common_days:
        if not _is_cn_bar_closed(day, now_utc):
            continue
        u = unadj[day]
        q = qfq[day]
        rows.append({
            "day": day,
            "open": u["open"],
            "close": u["close"],
            "adjusted_close": q["close"],
            "high": u["high"],
            "low": u["low"],
            "volume": u["volume"],
        })
    return reconstruct_multiplicative_etf_adj(rows)


def parse_eastmoney_fund_js(js_text: str, *, now_utc: datetime | None = None) -> tuple[str | None, list[dict]]:
    now_utc = now_utc or datetime.now(SHANGHAI)
    name_match = re.search(r'fS_name\s*=\s*"([^"]+)"', js_text)
    trend_match = re.search(r"Data_netWorthTrend\s*=\s*(\[.*?\]);", js_text, flags=re.DOTALL)
    if not trend_match:
        raise MarketDataError("未在天天基金响应中找到 Data_netWorthTrend")
    raw_items = json.loads(trend_match.group(1))
    by_day: dict[str, tuple[float, float | None]] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        ts_ms = _to_float(item.get("x"))
        nav = _to_float(item.get("y"))
        eq_ret = _to_float(item.get("equityReturn"))
        if ts_ms is None or nav is None or nav <= 0:
            continue
        day = datetime.fromtimestamp(ts_ms / 1000.0, tz=SHANGHAI).date().isoformat()
        if not _is_cn_bar_closed(day, now_utc):
            continue
        by_day[day] = (nav, eq_ret)

    rows: list[dict] = []
    adj = None
    prev_nav = None
    for day in sorted(by_day):
        nav, eq_ret = by_day[day]
        if adj is None:
            adj = nav
        elif eq_ret is not None and eq_ret > -99.9:
            adj = adj * (1.0 + eq_ret / 100.0)
        elif prev_nav and prev_nav > 0:
            adj = adj * (nav / prev_nav)
        prev_nav = nav
        rows.append({
            "day": day,
            "open": nav,
            "close": nav,
            "adjusted_close": round(adj, 6),
            "high": nav,
            "low": nav,
            "volume": None,
        })
    return (name_match.group(1).strip() if name_match else None), rows


def fetch_cn_fund_rows(spec: AssetSpec, *, now_utc: datetime | None = None) -> list[dict]:
    url = f"https://fund.eastmoney.com/pingzhongdata/{spec.source_code}.js"
    js_text = _http_get(url)
    _, rows = parse_eastmoney_fund_js(js_text, now_utc=now_utc)
    if not rows:
        raise MarketDataError(f"{spec.symbol} 未解析到有效净值序列")
    return rows


def parse_yahoo_chart_json(payload_text: str, *, now_utc: datetime | None = None, is_24h: bool = False) -> list[dict]:
    now_utc = now_utc or datetime.now(NEW_YORK)
    try:
        payload = json.loads(payload_text)
        result = payload["chart"]["result"][0]
        meta = result.get("meta") or {}
        tz_name = str(meta.get("exchangeTimezoneName") or "America/New_York")
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = NEW_YORK
            tz_name = "America/New_York"
        timestamps = result["timestamp"]
        quote = result["indicators"]["quote"][0]
        opens = quote.get("open") or []
        closes = quote.get("close") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        volumes = quote.get("volume") or []
        adj_list = ((result["indicators"].get("adjclose") or [{}])[0]).get("adjclose") or []
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise MarketDataError(f"Yahoo Finance 数据解析失败: {exc}") from exc

    reg_ts = _to_float(meta.get("regularMarketTime"))
    reg_price = _to_float(meta.get("regularMarketPrice"))
    reg_hi = _to_float(meta.get("regularMarketDayHigh"))
    reg_lo = _to_float(meta.get("regularMarketDayLow"))
    reg_vol = _to_float(meta.get("regularMarketVolume"))
    reg_dt = datetime.fromtimestamp(reg_ts, tz=tz) if reg_ts is not None else None
    reg_day = reg_dt.date().isoformat() if reg_dt is not None else None

    def _can_use_meta_close(day: str) -> bool:
        return (
            not is_24h
            and reg_dt is not None
            and reg_price is not None
            and reg_price > 0
            and reg_day == day
            and _is_us_bar_closed(day, now_utc, tz_name=tz_name)
            and (reg_dt.hour, reg_dt.minute) >= (13, 0)
        )

    by_day: dict[str, dict] = {}
    last_idx = len(timestamps) - 1
    for idx, ts in enumerate(timestamps):
        if ts is None:
            continue
        day = datetime.fromtimestamp(float(ts), tz=tz).date().isoformat()
        if is_24h:
            now_ex = now_utc.astimezone(tz)
            if day >= now_ex.date().isoformat() and (now_ex.hour, now_ex.minute) < (16, 10):
                continue
            if day > now_ex.date().isoformat():
                continue
        else:
            if not _is_us_bar_closed(day, now_utc, tz_name=tz_name):
                continue
        cl = _to_float(closes[idx] if idx < len(closes) else None)
        used_meta = False
        if cl is None or cl <= 0:
            if idx == last_idx and _can_use_meta_close(day):
                cl = reg_price
                used_meta = True
            else:
                continue
        op = _to_float(opens[idx] if idx < len(opens) else None) or cl
        hi = _to_float(highs[idx] if idx < len(highs) else None) or (reg_hi if used_meta else None) or max(op, cl)
        lo = _to_float(lows[idx] if idx < len(lows) else None) or (reg_lo if used_meta else None) or min(op, cl)
        adj = _to_float(adj_list[idx] if idx < len(adj_list) else None) or cl
        vol = _to_float(volumes[idx] if idx < len(volumes) else None)
        if vol is None and used_meta:
            vol = reg_vol
        by_day[day] = {
            "day": day,
            "open": op,
            "close": cl,
            "adjusted_close": adj if adj > 0 else cl,
            "high": max(hi, op, cl),
            "low": min(lo, op, cl),
            "volume": vol if vol is not None and vol >= 0 else None,
        }

    if (
        reg_day is not None
        and _can_use_meta_close(reg_day)
        and reg_day not in by_day
        and (not by_day or reg_day > max(by_day))
    ):
        by_day[reg_day] = {
            "day": reg_day,
            "open": reg_price,
            "close": reg_price,
            "adjusted_close": reg_price,
            "high": max(reg_hi or reg_price, reg_price),
            "low": min(reg_lo or reg_price, reg_price),
            "volume": reg_vol if reg_vol is not None and reg_vol >= 0 else None,
        }
    return [by_day[d] for d in sorted(by_day)]


def fetch_yahoo_rows(spec: AssetSpec, *, range_str: str = "10y", now_utc: datetime | None = None) -> list[dict]:
    encoded = urllib.parse.quote(spec.source_code, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?range={range_str}&interval=1d"
    raw = _http_get(url)
    is_24h = spec.source_code in ("CNY=X", "GC=F")
    rows = parse_yahoo_chart_json(raw, now_utc=now_utc, is_24h=is_24h)
    if not rows:
        raise MarketDataError(f"{spec.symbol} 未解析到有效 Yahoo 日线")
    return rows


def fetch_asset_history(
    spec: AssetSpec,
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    refresh: bool = False,
    now_utc: datetime | None = None,
) -> list[dict]:
    cache_file = cache_dir / f"{spec.symbol}.json"
    if not refresh and cache_file.is_file():
        payload = json.loads(cache_file.read_text(encoding="utf-8"))
        rows = payload.get("rows") or []
        if rows:
            return rows

    if spec.asset_type == "cn_index":
        rows = fetch_cn_index_rows(spec, now_utc=now_utc)
    elif spec.asset_type == "cn_etf":
        rows = fetch_cn_etf_rows(spec, now_utc=now_utc)
    elif spec.asset_type == "cn_fund":
        rows = fetch_cn_fund_rows(spec, now_utc=now_utc)
    elif spec.asset_type in ("us_index", "macro"):
        rows = fetch_yahoo_rows(spec, now_utc=now_utc)
    else:
        raise ValueError(f"未知资产类型: {spec.asset_type}")

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(
        json.dumps(
            {
                "symbol": spec.symbol,
                "name": spec.name,
                "asset_type": spec.asset_type,
                "market": spec.market,
                "count": len(rows),
                "start": rows[0]["day"],
                "end": rows[-1]["day"],
                "rows": rows,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return rows


def fetch_all_research_data(
    *,
    targets: tuple[AssetSpec, ...] = DEFAULT_TARGET_SPECS,
    macros: tuple[AssetSpec, ...] = DEFAULT_MACRO_SPECS,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    refresh: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, list[dict]]:
    data: dict[str, list[dict]] = {}
    for spec in (*macros, *targets):
        data[spec.symbol] = fetch_asset_history(
            spec,
            cache_dir=cache_dir,
            refresh=refresh,
            now_utc=now_utc,
        )
    return data


def infer_asset_spec(item: dict) -> AssetSpec:
    """支持 watchlist.json 简写（如仅写 symbol）或完整配置解析。"""
    symbol = str(item["symbol"]).strip().upper()
    if symbol in ALL_DEFAULT_SPECS and "asset_type" not in item:
        return ALL_DEFAULT_SPECS[symbol]
    if "asset_type" in item and "source_code" in item:
        return AssetSpec(
            symbol=symbol,
            name=str(item.get("name") or symbol),
            asset_type=str(item["asset_type"]),
            market=str(item.get("market") or ("US" if symbol.startswith(("US.", "MACRO.")) else "CN")),
            source_code=str(item["source_code"]),
            ext_lead_symbol=str(item.get("ext_lead_symbol") or "US.SPX"),
        )
    if symbol.startswith(("SH.", "SZ.")):
        ex, code = symbol.split(".", 1)
        return AssetSpec(
            symbol=symbol,
            name=str(item.get("name") or symbol),
            asset_type="cn_etf",
            market="CN",
            source_code=f"{ex.lower()}{code}",
            ext_lead_symbol=str(item.get("ext_lead_symbol") or "US.SPX"),
        )
    if symbol.startswith("FUND."):
        code = symbol.split(".", 1)[1]
        return AssetSpec(
            symbol=symbol,
            name=str(item.get("name") or symbol),
            asset_type="cn_fund",
            market="CN",
            source_code=code,
            ext_lead_symbol=str(item.get("ext_lead_symbol") or "US.SPX"),
        )
    if symbol.startswith("CN."):
        code = symbol.split(".", 1)[1]
        ex = "sh" if code.startswith(("0", "5", "6")) else "sz"
        return AssetSpec(
            symbol=symbol,
            name=str(item.get("name") or symbol),
            asset_type="cn_index",
            market="CN",
            source_code=f"{ex}{code}",
            ext_lead_symbol=str(item.get("ext_lead_symbol") or "US.SPX"),
        )
    raise ValueError(f"无法自动推断标的配置，请补齐 asset_type 与 source_code: {symbol}")


def load_watchlist_specs(path: Path = DEFAULT_WATCHLIST_PATH) -> tuple[AssetSpec, ...]:
    if not path.is_file():
        return DEFAULT_TARGET_SPECS
    items = json.loads(path.read_text(encoding="utf-8"))
    return tuple(infer_asset_spec(item) for item in items)


def fetch_watchlist_and_context(
    *,
    watchlist_path: Path = DEFAULT_WATCHLIST_PATH,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    refresh: bool = False,
    now_utc: datetime | None = None,
) -> tuple[tuple[AssetSpec, ...], dict[str, list[dict]]]:
    targets = load_watchlist_specs(watchlist_path)
    seen: dict[str, AssetSpec] = {}
    for spec in (*BACKGROUND_CONTEXT_SPECS, *targets):
        seen[spec.symbol] = spec
    data: dict[str, list[dict]] = {}
    for sym, spec in seen.items():
        data[sym] = fetch_asset_history(
            spec,
            cache_dir=cache_dir,
            refresh=refresh,
            now_utc=now_utc,
        )
    return targets, data


def align_context_index(
    target_market: str,
    target_day: str,
    ctx_market: str,
    ctx_days: list[str],
) -> int:
    """严格无未来函数跨时区对齐：返回 ctx_days 中在 target_market 于 target_day 收盘时刻已可观测的最新索引，无可用返回 -1。"""
    if not ctx_days:
        return -1
    if target_market == "CN" and ctx_market == "US":
        # A 股 D 日 15:00 收盘时，美股 D 日尚未开盘，只能看到严格早于 D 的美股/全球收盘数据
        return bisect_left(ctx_days, target_day) - 1
    # CN -> CN、US -> US、US -> CN (北京时间 D 日 15:00 早于美股 D 日收盘)
    return bisect_right(ctx_days, target_day) - 1

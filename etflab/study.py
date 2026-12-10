"""按冻结的交易日快照逐日推进策略和买入持有。"""
import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from .domain import (BAR_DEADLINE, FIVE_MINUTES, SHANGHAI, SUPPORTED, Bar, Rule, cents,
                     first_window_bars, price_tick, trade_windows, window_starts)
from .ledger import Ledger
from .performance import performance
from .strategies import Decision, Observation, VERSIONS, evaluate


@dataclass(frozen=True)
class OpenQuote:
    price: Decimal
    reference: Decimal
    lower: Decimal
    upper: Decimal
    active: bool


def _positions(ledger, account):
    return {row["security"]: row["qty"] for row in ledger.rows("""
        SELECT security,SUM(qty) qty FROM lot WHERE account=? GROUP BY security
    """, (account,))}


def _funds(ledger, account):
    return ledger.rows("""
        SELECT cash-COALESCE((SELECT SUM(frozen) FROM orders WHERE account=a.id),0) AS free
        FROM account a WHERE a.id=?
    """, (account,))[0]["free"]


def _lot_qty(count, lot):
    return int(max(count, 0) // lot) * lot


def _max_buy(desired, cash, limit, rule):
    lower, upper = 0, desired // rule.lot
    while lower < upper:
        middle = (lower + upper + 1) // 2
        amount = middle * rule.lot * limit
        if cents(amount) + rule.fee(amount) <= cash:
            lower = middle
        else:
            upper = middle - 1
    return lower * rule.lot


def desired_positions(decision, marks, previous_nav, rules):
    desired = {}
    for symbol, weight in decision.weights.items():
        if symbol not in rules or symbol not in marks:
            continue
        desired[symbol] = _lot_qty(Decimal(previous_nav) * weight / 100 / marks[symbol], rules[symbol].lot)
    if decision.budget is not None:
        desired["SH.510300"] = None
    return desired


def plan_side(ledger, account, signal_id, side, desired, quotes, rules,
              effective, start, end, budget=None):
    day = start.astimezone(SHANGHAI).date()
    current = _positions(ledger, account)
    submitted = set()
    for symbol, target in sorted(desired.items()):
        quote, rule = quotes.get(symbol), rules.get(symbol)
        if (quote is None or not quote.active or rule is None or not rule.applies(symbol, day)
                or not 0 < quote.lower <= quote.reference <= quote.upper):
            continue
        held = current.get(symbol, 0)
        buy = side == "buy"
        multiplier = Decimal("1.01") if buy else Decimal("0.99")
        limit = price_tick(quote.reference * multiplier, rule.tick, not buy)
        limit = min(quote.upper, max(limit, quote.lower))
        if buy:
            ceiling = _funds(ledger, account)
            if budget is not None:
                ceiling = min(ceiling, budget)
            maximum = _lot_qty(Decimal(ceiling) / 100 / limit, rule.lot) if target is None else max(0, target - held)
            qty = _max_buy(maximum, ceiling, limit, rule)
        else:
            qty = 0 if target is None else _lot_qty(held - target, rule.lot)
        if qty:
            ledger.submit(account, signal_id, symbol, side, qty, limit, effective, start, end, rule)
            submitted.add(symbol)
    return submitted


def trade_session(ledger, account, day, signal_id, decision, marks, previous_nav,
                  today_quotes, rules, revision, slippage, minute_bars=None, on_window=None):
    desired = desired_positions(decision, marks, previous_nav, rules)
    opening = datetime.combine(day, time(9, 30), SHANGHAI)
    windows = trade_windows(day) if minute_bars is not None else (
        (side, opening, opening + timedelta(seconds=1)) for side in ("sell", "buy")
    )
    for side, now, end in windows:
        if on_window is not None:
            on_window(now)
        submitted = plan_side(ledger, account, signal_id, side, desired, today_quotes, rules,
                              now - timedelta(seconds=1), now, end, decision.budget)
        if minute_bars is None:
            for symbol in sorted(submitted):
                quote, rule = today_quotes[symbol], rules[symbol]
                ledger.process_open(account, symbol, quote.price, quote.lower, quote.upper, True,
                                    False, now, revision, rule, slippage)
        if minute_bars is not None:
            for bar in first_window_bars(minute_bars, now, end):
                if bar.security in submitted:
                    ledger.process_bar(account, bar, bar.available, rules[bar.security], slippage)
            ledger.expire(end + BAR_DEADLINE + timedelta(microseconds=1))
    if minute_bars is None:
        ledger.expire(end + BAR_DEADLINE + timedelta(microseconds=1))


def _minutes(day, market, revision):
    bars = []
    for symbol, row in market.items():
        for item in row.get("minutes", []):
            end = datetime.fromisoformat(item["end"])
            available = datetime.fromisoformat(item["available"]) if "available" in item else end + timedelta(seconds=5)
            if end.utcoffset() is None or available.utcoffset() is None or end.astimezone(SHANGHAI).date() != day:
                raise ValueError("分钟快照缺少时区或交易日期不一致")
            start = end - FIVE_MINUTES
            if "start" in item and datetime.fromisoformat(item["start"]) != start:
                raise ValueError("分钟快照的 Bar 起止不一致")
            bars.append(Bar(
                symbol, start, end, available,
                Decimal(item["low"]), Decimal(item["high"]), Decimal(item["close"]),
                item["volume"], item.get("revision", revision), Decimal(row["lower"]), Decimal(row["upper"]),
                item["status_known"], item.get("halted", False), item["complete"],
            ))
    return bars


def _record_minute_coverage(summary, day, market, bars, quotes, rules, listed):
    qualified = {(bar.security, bar.start) for _, start, end in trade_windows(day)
                 for bar in first_window_bars(bars, start, end)}
    slots = [slot for _, start, end in trade_windows(day) for slot in window_starts(start, end)]
    for symbol, listed_date in listed.items():
        if day < listed_date:
            continue
        item = summary[symbol]
        item["expected"] += len(slots)
        item["inferred_input"] += sum(
            ("available" not in bar) or bool(bar.get("available_inferred"))
            for bar in market.get(symbol, {}).get("minutes", ())
        )
        for slot in slots:
            if (symbol, slot) in qualified and symbol in quotes and quotes[symbol].active and symbol in rules:
                item["qualified"] += 1
            else:
                item["missing_or_unusable"].append(slot.isoformat())


def run_daily(snapshot: Path, database: Path, strategy: str, first: date, last: date,
              initial=10_000_000, slippage=5):
    return run_study(snapshot, database, strategy, first, last, initial, slippage)


def _study_quotes(day, market, minute, frozen):
    opening = datetime.combine(day, time(9, 30), SHANGHAI)
    quotes = {}
    for symbol, row in market.items():
        if minute:
            if not row.get("reference_verified"):
                continue
            tradable = row["tradable"]
        else:
            if not row.get("open_verified"):
                continue
            if "open_available" in row:
                available = datetime.fromisoformat(row["open_available"])
                if available.utcoffset() is None or available > opening:
                    continue
            elif frozen:
                raise ValueError("冻结快照未保留开盘可用时点，请使用原始清单重新冻结")
            tradable = row.get("open_tradable", row["tradable"])
        quotes[symbol] = OpenQuote(Decimal(row.get("open", "0")), Decimal(row["reference"]),
                                  Decimal(row["lower"]), Decimal(row["upper"]), tradable)
    return quotes


def run_study(snapshot: Path, database: Path, strategy: str, first: date, last: date,
              initial=10_000_000, slippage=5, *, minute=False):
    if strategy not in VERSIONS or first > last or database.exists() or not 0 <= slippage <= 100:
        raise ValueError("无效策略、实验区间或数据库路径")
    raw = snapshot.read_bytes()
    version = hashlib.sha256(raw).hexdigest()
    payload = json.loads(raw)
    sessions = [date.fromisoformat(item["day"]) for item in payload["sessions"]]
    if sorted(set(sessions)) != sessions or first not in sessions or last not in sessions:
        raise ValueError("交易日历缺失、重复或顺序错误")
    listed = {code: date.fromisoformat(day) for code, day in payload["listed"].items()}
    if not set(listed) <= set(SUPPORTED) or "SH.510300" not in listed:
        raise ValueError("标的超出白名单或缺少基准")
    if any(date.fromisoformat(day) <= last for day in payload["unsupported_actions"]):
        raise ValueError("快照包含报告截止前未支持的权益事件，请采用已核对的新起点")
    for ranges in payload["rules"].values():
        starts = [date.fromisoformat(item["start"]) for item in ranges]
        ends = [date.fromisoformat(item["end"]) for item in ranges]
        if any(start > end for start, end in zip(starts, ends)) or any(a >= b for a, b in zip(ends, starts[1:])):
            raise ValueError("规则有效期重叠或顺序错误")
    registration_days = {event["id"]: day for day, entry in zip(sessions, payload["sessions"])
                         for event in entry.get("cash_events", []) if event["stage"] == "registered"}
    no_entitlement = set()
    ledger = Ledger(database)
    ledger.initialize()
    for account in ("strategy", "benchmark"):
        ledger.create_account(account, initial)
    history = {symbol: [] for symbol in listed}
    previous_prices = {}
    previous_nav = initial
    pending = None
    last_weight = None
    benchmark_entry_day = None
    months = set()
    minute_coverage = {symbol: {"expected": 0, "qualified": 0, "inferred_input": 0,
                                "missing_or_unusable": []} for symbol in sorted(listed)}

    def _event_effective(event_day: date, event: dict) -> datetime:
        if "effective" in event:
            eff = datetime.fromisoformat(event["effective"])
            if eff.utcoffset() is None:
                raise ValueError("权益事件生效时间缺少时区")
            return eff
        if event["stage"] == "receivable":
            return datetime.combine(event_day, time(9, 0), SHANGHAI)
        return datetime.combine(event_day, time(15, 30), SHANGHAI)

    for index, (day, entry) in enumerate(zip(sessions, payload["sessions"])):
        if day > last:
            break
        close_time = datetime.combine(day, time(18), SHANGHAI)
        market = entry["market"]
        prices = {}
        for symbol, row in market.items():
            if symbol not in history:
                raise ValueError("数据与标的池不一致")
            available = datetime.fromisoformat(row["available"])
            if available.utcoffset() is None:
                raise ValueError("行情可用时间缺少时区")
            adjusted = Decimal(row["adjusted"])
            if row["verified"]:
                history[symbol].append(Observation(day, available, adjusted))
            if available <= close_time and row["verified"]:
                prices[symbol] = Decimal(row["close"])
        if day >= first:
            day_cash_events = entry.get("cash_events", [])
            applied_events: set[int] = set()

            def _apply_due_cash_events(as_of: datetime):
                for ev_idx, event in enumerate(day_cash_events):
                    if ev_idx in applied_events:
                        continue
                    event_id, security, stage = event["id"], event["security"], event["stage"]
                    registered = registration_days.get(event_id)
                    if stage == "registered" or (registered is not None and registered < first):
                        continue
                    eff = _event_effective(day, event)
                    if eff > as_of:
                        continue
                    for account in ("strategy", "benchmark"):
                        key = (account, event_id)
                        if key in no_entitlement:
                            continue
                        if registered is None and stage in ("receivable", "paid") and not ledger.rows("""
                            SELECT 1 FROM fill f JOIN orders o ON o.id=f.order_id
                            WHERE o.account=? AND o.security=? AND o.side='buy' LIMIT 1
                        """, (account, security)):
                            no_entitlement.add(key)
                            continue
                        ledger.dividend(account, event_id, security, stage, Decimal(event["per_share"]))
                    applied_events.add(ev_idx)

            _apply_due_cash_events(datetime.combine(day, time(9, 30), SHANGHAI))
            rules = {}
            for symbol, versions in payload["rules"].items():
                for item in versions:
                    rule = Rule(symbol, item["version"], date.fromisoformat(item["start"]), date.fromisoformat(item["end"]),
                                item["source"], item["same_day_sell"], item["lot"], Decimal(item["tick"]),
                                item["fee_bps"], item["min_fee"])
                    if rule.applies(symbol, day):
                        rules[symbol] = rule
            quotes = _study_quotes(day, market, minute, "cutoff" in payload)
            minute_bars = _minutes(day, market, version) if minute else None
            if minute_bars is not None:
                _record_minute_coverage(minute_coverage, day, market, minute_bars, quotes, rules, listed)
            if benchmark_entry_day is None and "SH.510300" in quotes and "SH.510300" in rules:
                trade_session(ledger, "benchmark", day, f"benchmark:{day}", Decision({}, "同期买入持有", initial),
                              previous_prices, initial, quotes, rules, version, slippage, minute_bars,
                              on_window=_apply_due_cash_events)
                if _positions(ledger, "benchmark").get("SH.510300", 0) > 0:
                    benchmark_entry_day = str(day)
            if pending is not None:
                signal_id, decision = pending
                trade_session(ledger, "strategy", day, signal_id, decision, previous_prices,
                              previous_nav, quotes, rules, version, slippage, minute_bars,
                              on_window=_apply_due_cash_events)
                if decision.budget is not None:
                    months.add((day.year, day.month))
                last_weight = decision.weights.get("SH.510300")
            _apply_due_cash_events(close_time)
            for event in day_cash_events:
                if event["stage"] == "registered":
                    for account in ("strategy", "benchmark"):
                        ledger.dividend(account, event["id"], event["security"], event["stage"], Decimal(event["per_share"]))
            previous_nav = ledger.mark("strategy", day, prices, version, entry["verified"])
            ledger.mark("benchmark", day, prices, version, entry["verified"])
            if not all(ledger.reconcile(account) for account in ("strategy", "benchmark")):
                raise RuntimeError("账户对账失败")
        pending = None
        if previous_nav is not None and entry["verified"] and index + 1 < len(sessions) and sessions[index + 1] >= first:
            qty = _positions(ledger, "strategy").get("SH.510300", 0)
            current = Decimal(cents(qty * prices.get("SH.510300", Decimal(0)))) / previous_nav if previous_nav else None
            decision = evaluate(strategy, history, listed, sessions, index, close_time, current,
                                last_weight, months, _funds(ledger, "strategy"))
            if decision is not None:
                signal_id = f"{strategy}:{day}"
                detail = json.dumps({"snapshot": version, "reason": decision.reason,
                                     "weights": decision.weights, "budget": decision.budget}, default=str)
                with ledger.transaction() as db:
                    db.execute("INSERT INTO signal VALUES(?,?,?,?,?)",
                               (signal_id, "strategy", str(day), VERSIONS[strategy], detail))
                pending = (signal_id, decision)
        previous_prices = prices
    reporting_sessions = [day for day in sessions if first <= day <= last]
    result = {
        "mode": "历史分钟回放" if minute else "日线近似，容量未建模",
        "snapshot": version, "version": VERSIONS[strategy],
    }
    if minute:
        result["arrival"] = "使用记录的时间，缺失时推定为结束后五秒"
        result["minute_coverage"] = minute_coverage
    for account in ("strategy", "benchmark"):
        marks = ledger.rows("SELECT * FROM mark WHERE account=? ORDER BY day", (account,))
        fills = ledger.rows("SELECT f.* FROM fill f JOIN orders o ON f.order_id=o.id WHERE o.account=?", (account,))
        accepted = ledger.rows("SELECT COALESCE(SUM(qty),0) qty FROM orders WHERE account=? AND state!='rejected'",
                               (account,))[0]["qty"]
        result[account] = performance(marks, reporting_sessions, initial, fills, accepted)
        if account == "benchmark":
            result[account]["entry_day"] = benchmark_entry_day
            result[account]["invested_ratio"] = round(sum(entry["gross"] for entry in fills) / initial, 6) if initial and fills else 0.0
    strategy_return = result["strategy"]["cumulative_return"]
    benchmark_return = result["benchmark"]["cumulative_return"]
    result["excess_return"] = strategy_return - benchmark_return if (
        strategy_return is not None and benchmark_return is not None
        and result["strategy"]["missing"] == result["benchmark"]["missing"]
    ) else None
    return result

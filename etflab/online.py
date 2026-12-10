"""在线模拟只消费已测过准入的规范化行情，历史推定时间无法通过。"""
import hashlib
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from .admission import Observation as FeedObservation, assess, expected_starts
from .domain import (BAR_DEADLINE, FIVE_MINUTES, SHANGHAI, SUPPORTED, Bar, Rule, first_window_bars,
                     local_day, price_tick, trade_windows)
from .ledger import stamp
from .strategies import Decision, Observation, VERSIONS, evaluate
from .study import OpenQuote, _funds, _positions, desired_positions, plan_side

TRIAL_VERSION = "online-acceptance-v1"
TRIAL_CAPITAL = 200_000


def arm_trial(root, ledger, execution_day, now):
    feed = json.loads((root / "online-feed.json").read_text())
    calendar = feed["calendar"]
    value = str(execution_day)
    if (not feed["calendar_source"] or calendar != sorted(set(calendar)) or value not in calendar
            or not 0 < calendar.index(value) < len(calendar) - 1 or execution_day <= local_day(now)):
        raise ValueError("试单只能登记在已核验日历内的未来交易日，且须有前后交易日")
    name = f"acceptance-{value}"
    with ledger.transaction() as db:
        if not db.execute("SELECT 1 FROM acceptance_trial WHERE account=?", (name,)).fetchone():
            if db.execute("SELECT 1 FROM account WHERE id=?", (name,)).fetchone():
                raise ValueError("验收账户名已被普通账户占用")
            db.execute("INSERT INTO account(id,initial_cash,cash,strategy) VALUES(?,?,?,?)",
                       (name, TRIAL_CAPITAL, TRIAL_CAPITAL, TRIAL_VERSION))
            db.execute("INSERT INTO cashflow VALUES(?,?,?)", (name, "initial", TRIAL_CAPITAL))
            db.execute("INSERT INTO acceptance_trial VALUES(?,?)", (name, value))
    return name


def _datetime(value):
    parsed = datetime.fromisoformat(value)
    local_day(parsed)
    return parsed


def _observations(rows):
    for row in rows:
        bar = Bar(
            row["security"], _datetime(row["start"]), _datetime(row["end"]),
            _datetime(row["available"]), Decimal(row["low"]), Decimal(row["high"]),
            Decimal(row["close"]), row["volume"], row["revision"], Decimal(row["lower"]),
            Decimal(row["upper"]), row["status_known"] is True, row["halted"] is True,
            row["complete"] is True,
        )
        yield FeedObservation(bar, row["source"], _datetime(row["received"]),
                              row["retention_confirmed"] is True, row["units_confirmed"] is True,
                              row["time_confirmed"] is True, row["interval_confirmed"] is True,
                              row.get("inferred", True) is not False)


def capture_rows(root, day, rejected=False):
    suffix = ".rejected.jsonl" if rejected else ".jsonl"
    path = root / "observations" / f"{day}{suffix}"
    if not path.is_file():
        return
    with path.open() as source:
        for line in source:
            if not line.endswith("\n"):
                break
            yield json.loads(line)


def observe_market_quality(root, payload, sessions, *, stable=False):
    calendar = [date.fromisoformat(item) for item in payload["calendar"]]
    consecutive = any(calendar[index:index + len(sessions)] == sessions for index in range(len(calendar)))
    if not consecutive or sorted(set(calendar)) != calendar or not payload["calendar_source"]:
        return assess([], [], stable=stable)
    rows = list(payload.get("admission", []))
    for day in sessions:
        rows.extend(capture_rows(root, day))
    observations = [item for item in _observations(rows) if item.source == payload["source"]]
    result = assess(sessions, observations, stable=stable)
    result["source"] = payload["source"]
    result["sessions"] = [str(day) for day in sessions]
    result["rejections"] = {str(day): list(capture_rows(root, day, rejected=True)) for day in sessions}
    revisions = {}
    for item in observations:
        key = f"{item.bar.security} {item.bar.start.isoformat()}"
        revisions.setdefault(key, set()).add(item.bar.revision)
    result["revised_bars"] = {key: sorted(versions) for key, versions in revisions.items() if len(versions) > 1}
    return result


def _trading_rules(records, day):
    result = {}
    for symbol in SUPPORTED:
        for raw in records.get(symbol, []):
            if not raw.get("verified") or not raw.get("source"):
                continue
            rule = Rule(symbol, raw["version"], date.fromisoformat(raw["start"]), date.fromisoformat(raw["end"]),
                        raw["source"], raw["same_day_sell"], raw["lot"], Decimal(raw["tick"]),
                        raw["fee_bps"], raw["min_fee"])
            if rule.applies(symbol, day):
                if symbol in result:
                    raise ValueError("存在重叠的标的规则")
                result[symbol] = rule
    return result


def _reference(rows, day):
    officials = {}
    market_open = datetime.combine(day, time(9, 30), SHANGHAI)
    for symbol, item in rows.items():
        if (symbol in SUPPORTED and item["verified"] is True and item.get("source")
                and _datetime(item["available"]) <= market_open and item["active"] is True):
            officials[symbol] = OpenQuote(
                Decimal(0), Decimal(item["reference"]), Decimal(item["lower"]), Decimal(item["upper"]), True
            )
    return officials


def _log(ledger, category, account, day, slot, result):
    with ledger.transaction() as db:
        db.execute("INSERT OR IGNORE INTO operation VALUES(?,?,?,?,?)",
                   (category, account, str(day), slot, result))


def _already_logged(ledger, category, account, day, slot):
    return bool(ledger.rows("SELECT 1 FROM operation WHERE kind=? AND instance=? AND day=? AND slot=?",
                            (category, account, str(day), slot)))


def _clock(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), SHANGHAI)


def _known_close_prices(source, now):
    prices = {}
    for symbol, row in source.get("daily", {}).items():
        if symbol in SUPPORTED and row["verified"] is True and _datetime(row["available"]) <= now:
            price = Decimal(row["close"])
            if price.is_finite() and price > 0:
                prices[symbol] = price
    return prices


def bar_matches_reference(bar, ref) -> bool:
    return ref is not None and ref.lower == bar.lower and ref.upper == bar.upper


def _verified_execution_bars(events, references):
    for item in events:
        bar = item.bar
        if bar_matches_reference(bar, references.get(bar.security)) and item.eligible():
            yield bar


def process_day(root, ledger, now, clock=None):
    day = local_day(now)
    feed = root / "online-feed.json"
    if not feed.is_file():
        _log(ledger, "market", "online", day, "admission", "缺少已核验的在线数据清单")
        return
    try:
        payload = json.loads(feed.read_text())
        sessions = [date.fromisoformat(item) for item in payload["calendar"]]
        proof_days = [date.fromisoformat(item) for item in payload["admission_sessions"]]
        validated_source = payload["source"]
        if (not validated_source or len(proof_days) != 3 or proof_days[-1] > day
                or (proof_days[-1] == day and now < _clock(day, 15, 30))
                or observe_market_quality(root, payload, proof_days)["status"] != "pass"):
            _log(ledger, "market", "online", day, "admission", "行情准入未通过")
            return
        if day not in sessions:
            return
        position = sessions.index(day)
        if not position or position + 1 >= len(sessions):
            raise ValueError("在线日历缺少前后交易日")
        feed_day = payload["days"].get(str(day), {})
        rules = _trading_rules(payload["rules"], day)
        if set(rules) != set(SUPPORTED):
            _log(ledger, "market", "online", day, "rules", "交易规则缺失或未核验")
            return
        _backfill_marks(ledger, day, now, payload["days"])
        references = _reference(feed_day.get("references", {}), day)
        rows = [*feed_day.get("minutes", []), *capture_rows(root, day)]
        bars = sorted((row for row in _observations(rows) if row.source == validated_source),
                      key=lambda row: row.bar.available)
        for account in ledger.rows("""
            SELECT a.id,a.strategy,a.state,a.initial_cash,b.benchmark,t.execution_day FROM account a
            LEFT JOIN online_benchmark b ON b.account=a.id
            LEFT JOIN acceptance_trial t ON t.account=a.id
            WHERE a.strategy IS NOT NULL AND a.state IN ('active','paused','stopped') ORDER BY a.id
        """):
            if account["execution_day"] and account["execution_day"] > str(sessions[position + 1]):
                continue
            consistent = ledger.reconcile(account["id"])
            if consistent:
                current = clock() if clock else now
                if local_day(current) == day:
                    try:
                        _run_account(ledger, account, sessions, position, current, feed_day,
                                     rules, references, bars, payload, clock)
                    except (ValueError, ArithmeticError) as exc:
                        consistent = False
                        _log(ledger, "settlement", account["id"], day, "failed", str(exc))
            if now >= _clock(day, 15, 30) or not consistent:
                with ledger.transaction() as db:
                    db.execute("""
                        INSERT INTO operation VALUES('reconcile',?,?,'postclose',?)
                        ON CONFLICT(kind,instance,day,slot) DO UPDATE SET result=excluded.result
                        WHERE excluded.result='失败'
                    """, (account["id"], str(day), "通过" if consistent else "失败"))
    except (KeyError, ValueError, OSError, ArithmeticError, TypeError) as exc:
        _log(ledger, "market", "online", day, "invalid", f"行情清单无效 · {type(exc).__name__}")


def _run_account(ledger, account, sessions, position, now, today, rules, references, events, payload, clock):
    day = sessions[position]
    previous = sessions[position - 1]
    name = account["id"]
    benchmark = account["benchmark"]
    actions = today.get("cash_events", [])
    payload_days = payload.get("days", {})
    _advance_dividends(ledger, name, day, now, actions, registered=False, payload_days=payload_days)
    if benchmark:
        _advance_dividends(ledger, benchmark, day, now, actions, registered=False, payload_days=payload_days)
    active = account["state"] == "active"
    signals = ledger.rows("SELECT * FROM signal WHERE account=? AND day=?", (name, str(previous))) if active else []
    signal = signals[0] if signals else None
    trial = account["execution_day"] is not None
    if trial and account["execution_day"] != str(day):
        signal = None
    desired = None
    decision = None
    if signal:
        data = json.loads(signal["data"])
        decision = Decision({symbol: Decimal(weight) for symbol, weight in data["weights"].items()},
                            data["reason"], data["budget"])
        desired = desired_positions(decision, {symbol: Decimal(price) for symbol, price in data["prices"].items()},
                                    data["nav"], rules)
    if signal or (active and not trial):
        for side, start, end in trade_windows(day):
            if signal and start - timedelta(seconds=45) <= now < end and not _already_logged(ledger, "submit", name, day, side):
                if trial:
                    symbols = _plan_trial(ledger, name, signal["id"], references, rules, now, start, end) if side == "buy" else set()
                else:
                    symbols = plan_side(ledger, name, signal["id"], side, desired, references, rules,
                                        now, start, end, decision.budget)
                _log(ledger, "submit", name, day, side, "已处理 " + "、".join(sorted(symbols))
                     if symbols else "没有符合条件的委托或缺少盘前参考价")
            if active and not trial and side == "buy" and start - timedelta(seconds=45) <= now < end and "SH.510300" in references:
                benchmark = benchmark or _open_benchmark(ledger, account)
                has_pos = _positions(ledger, benchmark).get("SH.510300", 0) > 0
                has_order = bool(ledger.rows(
                    "SELECT 1 FROM orders WHERE account=? AND (day=? OR state IN ('pending','partial')) LIMIT 1",
                    (benchmark, str(day)),
                ))
                if not has_pos and not has_order:
                    plan_side(ledger, benchmark, f"benchmark:{day}", "buy", {"SH.510300": None},
                              references, rules, now, start, end, _funds(ledger, benchmark))
            if signal and now >= end and not _already_logged(ledger, "submit", name, day, side):
                _log(ledger, "submit", name, day, side, "错过委托窗口")
            visible_at = clock() if clock else now
            visible = _verified_execution_bars(
                (item for item in events if item.bar.available <= visible_at), references
            )
            for bar in first_window_bars(visible, start, end):
                current = clock() if clock else now
                if bar.security in rules and bar.available <= current <= bar.end + BAR_DEADLINE:
                    if signal:
                        ledger.process_bar(name, bar, current, rules[bar.security])
                    if benchmark and active and not trial and side == "buy" and bar.security == "SH.510300":
                        ledger.process_bar(benchmark, bar, current, rules[bar.security])
    if active:
        _record_coverage(ledger, name, day, now, signal, events)
    if now >= _clock(day, 15, 30):
        _advance_dividends(ledger, name, day, now, actions, registered=True, payload_days=payload_days)
        if benchmark:
            _advance_dividends(ledger, benchmark, day, now, actions, registered=True, payload_days=payload_days)
        _settle(ledger, account, benchmark, sessions, position, now, today, payload)


def _open_benchmark(ledger, account):
    key = "benchmark:" + hashlib.sha256(account["id"].encode()).hexdigest()
    capital = account["initial_cash"]
    with ledger.transaction() as db:
        db.execute("INSERT INTO account(id,initial_cash,cash) VALUES(?,?,?)", (key, capital, capital))
        db.execute("INSERT INTO cashflow VALUES(?,?,?)", (key, "initial", capital))
        db.execute("INSERT INTO online_benchmark VALUES(?,?)", (account["id"], key))
    return key


def _plan_trial(ledger, account, signal, references, rules, now, start, end):
    symbol = "SH.510300"
    quote = references.get(symbol)
    rule = rules[symbol]
    if quote is None or rule.lot != 100 or not 0 < quote.lower <= quote.reference <= quote.upper:
        return set()
    limit = price_tick(quote.reference * Decimal("1.01"), rule.tick, upward=False)
    limit = min(quote.upper, max(quote.lower, limit))
    ledger.submit(account, signal, symbol, "buy", 100, limit, now, start, end, rule)
    return {symbol}


def _record_coverage(ledger, account, day, now, signal, events):
    starts = [start for start in expected_starts(day) if now > start + FIVE_MINUTES + BAR_DEADLINE]
    if not starts:
        return
    with ledger.transaction() as db:
        logged = {row["slot"] for row in db.execute("""
            SELECT slot FROM operation WHERE kind='window' AND instance=? AND day=?
        """, (account, str(day)))}
        required = [(symbol, start, f"{symbol} {start:%H:%M}") for start in starts for symbol in SUPPORTED]
        for symbol, start, slot in required:
            if slot in logged:
                continue
            if not signal:
                result = "无前一交易日有效信号"
            elif db.execute("SELECT 1 FROM consumption WHERE account=? AND security=? AND start=?",
                            (account, symbol, stamp(start))).fetchone():
                result = "已在时限内消费"
            elif any(item.bar.security == symbol and item.bar.start == start and item.eligible()
                     for item in events):
                result = "有合格行情但未在时限内消费，检查调度或盘前参考价"
            else:
                result = "无合格行情，未补撮合"
            db.execute("INSERT INTO operation VALUES('window',?,?,?,?)",
                       (account, str(day), slot, result))


def _find_historical_dividend_stage(payload_days, event_id, security, per_share, stage, before_day):
    matches = []
    for day_str, day_data in (payload_days or {}).items():
        try:
            ev_day = date.fromisoformat(day_str)
        except ValueError:
            continue
        if ev_day >= before_day:
            continue
        for ev in day_data.get("cash_events", []):
            if (ev.get("id") == event_id and ev.get("security") == security
                    and ev.get("stage") == stage and ev.get("verified") is True
                    and Decimal(str(ev["per_share"])) == per_share):
                matches.append(ev_day)
    return min(matches) if matches else None


def _advance_dividends(ledger, account, day, now, events, registered, payload_days=None):
    for event in events:
        stage = event["stage"]
        effective = _datetime(event["effective"])
        if ((stage == "registered") == registered and event["verified"] is True
                and local_day(effective) == day and effective <= now
                and event["security"] in SUPPORTED):
            per_share = Decimal(event["per_share"])
            if not registered:
                has_ent = ledger.rows(
                    "SELECT stage FROM entitlement WHERE account=? AND event=?",
                    (account, event["id"]),
                )
                if not has_ent:
                    reg_day = _find_historical_dividend_stage(
                        payload_days, event["id"], event["security"], per_share, "registered", day
                    )
                    if reg_day is not None:
                        ledger.register_dividend_as_of(
                            account, event["id"], event["security"], per_share, reg_day
                        )
                        has_ent = ledger.rows(
                            "SELECT stage FROM entitlement WHERE account=? AND event=?",
                            (account, event["id"]),
                        )
                if has_ent and stage == "paid" and has_ent[0]["stage"] == "registered":
                    ex_day = _find_historical_dividend_stage(
                        payload_days, event["id"], event["security"], per_share, "receivable", day
                    )
                    if ex_day is not None:
                        ledger.dividend(account, event["id"], event["security"], "receivable", per_share)
                if not has_ent and not ledger.rows("""
                    SELECT 1 FROM lot WHERE account=? AND security=? AND day<? LIMIT 1
                """, (account, event["security"], str(day))):
                    continue
            ledger.dividend(account, event["id"], event["security"], stage, per_share)


def _settle(ledger, account, benchmark, sessions, position, now, today, payload):
    day = sessions[position]
    name = account["id"]
    if _already_logged(ledger, "close", name, day, "final"):
        return
    prices = _known_close_prices(today, now)
    verified_equity = today.get("equity_verified") is True
    complete = verified_equity and set(prices) == set(SUPPORTED)
    nav = ledger.mark(name, day, prices, today.get("version", "缺少盘后版本"), complete,
                      preserve_equity=verified_equity)
    if benchmark and ledger.reconcile(benchmark):
        ledger.mark(benchmark, day, prices, today.get("version", "缺少盘后版本"), complete,
                    preserve_equity=verified_equity)
    if account["state"] != "active":
        if nav is not None:
            _log(ledger, "close", name, day, "final", "净值已结算，策略未启用")
        return
    if now > _clock(day, 18):
        _log(ledger, "signal", name, day, "close", "错过盘后信号截止时刻")
        if nav is not None:
            _log(ledger, "close", name, day, "final", "净值补记")
        return
    if nav is None:
        return
    if account["execution_day"] is not None:
        if account["execution_day"] == str(sessions[position + 1]):
            decision = Decision({}, "阶段 D 单次小额模拟验收", TRIAL_CAPITAL)
            _store_signal(ledger, name, day, TRIAL_VERSION, decision, nav, prices, today["version"])
        _log(ledger, "close", name, day, "final", "验收账户净值已结算")
        return
    history = {symbol: [] for symbol in SUPPORTED}
    listed = {symbol: date.fromisoformat(payload["listed"][symbol]) for symbol in SUPPORTED}
    for key, runtime_day in payload["days"].items():
        for symbol, row in runtime_day.get("daily", {}).items():
            if symbol in history and row["verified"] is True and runtime_day.get("equity_verified") is True:
                history[symbol].append(Observation(date.fromisoformat(key), _datetime(row["available"]),
                                                   Decimal(row["adjusted"])))
    last = ledger.rows("SELECT data FROM signal WHERE account=? ORDER BY day DESC LIMIT 1", (name,))
    last_weight = None
    if last:
        recorded = json.loads(last[0]["data"])["weights"].get("SH.510300")
        last_weight = Decimal(recorded) if recorded is not None else None
    qty = _positions(ledger, name).get("SH.510300", 0)
    current = Decimal(qty * 100) * prices["SH.510300"] / nav if nav else None
    strategy = account["strategy"]
    decision = evaluate(strategy, history, listed, sessions, position, now, current,
                        last_weight, cash=_funds(ledger, name))
    if decision:
        _store_signal(ledger, name, day, VERSIONS[strategy], decision, nav, prices, today["version"])
    _log(ledger, "close", name, day, "final", "净值和策略已结算")


def _store_signal(ledger, name, day, version, decision, nav, prices, snapshot):
    detail = json.dumps({"weights": decision.weights, "reason": decision.reason, "budget": decision.budget,
                         "nav": nav, "prices": prices, "snapshot": snapshot}, default=str)
    with ledger.transaction() as db:
        db.execute("INSERT OR IGNORE INTO signal VALUES(?,?,?,?,?)",
                   (f"{name}:{day}", name, str(day), version, detail))


def _backfill_marks(ledger, day, now, history):
    pending = ledger.rows("""
        SELECT account,day FROM pending_mark_position WHERE day<? ORDER BY day,account
    """, (str(day),))
    for item in pending:
        source = history.get(item["day"], {})
        if not source.get("version") or source.get("equity_verified") is not True:
            continue
        prices = _known_close_prices(source, now)
        if set(prices) == set(SUPPORTED) and ledger.finalize_delayed_mark(
                item["account"], item["day"], prices, source["version"]):
            _log(ledger, "close", item["account"], item["day"], "backfill", "按当日已固化的资金与持仓补记净值")

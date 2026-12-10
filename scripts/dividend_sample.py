"""用 510300 真实日线及上交所分红公告核对应收和发放。"""
import argparse
import csv
import hashlib
import json
from datetime import date, datetime, time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from etflab.domain import SHANGHAI
from etflab.ledger import Ledger
from etflab.study import run_daily

SYMBOL = "SH.510300"
ANNOUNCEMENT = "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-01-12/510300_20260112_VTCZ.pdf"
RULE = "https://www.sse.com.cn/lawandrules/sselawsrules2025/repeal/rules/c/c_20250612_10824490.shtml"
START, BOOK, EX, PAY = (date(2026, 1, day) for day in (5, 16, 19, 27))
FIRST_INPUT = date(2025, 12, 31)
DIVIDEND = Decimal("0.123")
TICK = Decimal("0.001")


def create_snapshot(daily_file, snapshot):
    content = daily_file.read_bytes()
    rows = {date.fromisoformat(row["date"]): row for row in csv.DictReader(content.decode().splitlines())
            if str(FIRST_INPUT) <= row["date"] <= str(PAY)}
    if set((FIRST_INPUT, START, BOOK, EX, PAY)) - rows.keys():
        raise ValueError("实际行情缺少交易日或分红关键日")
    sessions = []
    previous = level = None
    stages = {BOOK: "registered", EX: "receivable", PAY: "paid"}
    for day, row in sorted(rows.items()):
        opening, high, low, closing = (Decimal(row[field]) for field in ("open", "high", "low", "close"))
        if not 0 < low <= min(opening, closing) <= max(opening, closing) <= high or int(row["volume"]) <= 0:
            raise ValueError(f"日线无效 {day}")
        share_cash = DIVIDEND if day == EX else Decimal(0)
        reference = (previous or closing) - share_cash
        level = closing if level is None else level * (closing + share_cash) / previous
        previous = closing
        values = {
            "open": str(opening), "close": str(closing), "adjusted": str(level), "reference": str(reference),
            "upper": str((reference * Decimal("1.1")).quantize(TICK, ROUND_HALF_UP)),
            "lower": str((reference * Decimal("0.9")).quantize(TICK, ROUND_HALF_UP)),
            "available": datetime.combine(day, time(17), SHANGHAI).isoformat(),
            "verified": True, "open_verified": True, "tradable": True,
        }
        events = []
        if day in stages:
            events.append({"id": "510300-20260112", "security": SYMBOL, "stage": stages[day],
                           "per_share": str(DIVIDEND), "source": ANNOUNCEMENT})
        sessions.append({"day": str(day), "verified": True, "market": {SYMBOL: values}, "cash_events": events})
    data = {"source": "Sina", "input_sha256": hashlib.sha256(content).hexdigest(),
            "note": "历史可用时点推定为当日 17:00，价限参考昨收，除息日扣分红。",
            "sessions": sessions, "unsupported_actions": [], "listed": {SYMBOL: "2012-05-28"},
            "rules": {SYMBOL: [{"version": "sse-2023-sample", "start": "2023-02-17", "end": "2026-07-05",
                                "source": RULE, "same_day_sell": False, "lot": 100,
                                "tick": str(TICK), "fee_bps": 3, "min_fee": 500}]}}
    with snapshot.open("x") as out:
        json.dump(data, out, ensure_ascii=False)


def verify_dividend(daily_file, output):
    output.mkdir(exist_ok=False)
    snapshot = output / "snapshot.json"
    create_snapshot(daily_file, snapshot)
    ledger_path = output / "research.db"
    run_daily(snapshot, ledger_path, "monthly", START, PAY)
    ledger = Ledger(ledger_path)
    result = []
    for account in ("strategy", "benchmark"):
        position = ledger.rows("SELECT SUM(qty) AS qty FROM lot WHERE security=? AND account=?",
                               (SYMBOL, account))[0]["qty"]
        if not position:
            raise RuntimeError(f"{account} 在登记日前没有持仓")
        expected = int(position * DIVIDEND * 100)
        marks = {row["day"]: row for row in ledger.rows("""
            SELECT day,cash,receivable FROM mark WHERE account=? AND day IN (?,?,?) AND final=1
        """, (account, str(BOOK), str(EX), str(PAY)))}
        registered, ex_date, paid = (marks[str(day)] for day in (BOOK, EX, PAY))
        flows = ledger.rows("""
            SELECT amount FROM cashflow WHERE account=? AND event='dividend:510300-20260112'
        """, (account,))
        if (registered["receivable"] != 0 or ex_date["cash"] != registered["cash"]
                or ex_date["receivable"] != expected or paid["receivable"] != 0
                or paid["cash"] - registered["cash"] != expected or flows != [{"amount": expected}]):
            raise RuntimeError(f"{account} 分红会计验收失败")
        result.append({"account": account, "eligible_shares": position, "dividend_cents": expected})
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("daily", type=Path)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify_dividend(args.daily, args.new_directory), ensure_ascii=False, indent=2))

"""用现有双标的真实日线验收三种策略及同期基准。"""
import argparse
import csv
import hashlib
import json
from datetime import date, datetime, time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from etflab.domain import SHANGHAI
from etflab.ledger import Ledger
from etflab.strategies import VERSIONS
from etflab.study import run_daily
from scripts.replay_sample import RULE_SOURCES

WARMUP = date(2026, 2, 2)
FIRST = date(2026, 8, 3)
LAST = date(2026, 12, 9)
RULE_START = date(2026, 7, 6)
INPUTS = {"SH.510300": "sh510300-sina-day.csv", "SZ.159934": "sz159934-sina-day.csv"}
LISTED = {"SH.510300": "2012-05-28", "SZ.159934": "2013-12-16"}
TICK = Decimal("0.001")


def sample_snapshot(directory, destination):
    markets, checksums = {}, {}
    for symbol, filename in INPUTS.items():
        raw = (directory / filename).read_bytes()
        checksums[symbol] = hashlib.sha256(raw).hexdigest()
        market = {}
        for row in csv.DictReader(raw.decode().splitlines()):
            day = date.fromisoformat(row["date"])
            if not WARMUP <= day <= LAST:
                continue
            if day in market:
                raise ValueError(f"{symbol} {day} 日线重复")
            opening, high, low, closing = (Decimal(row[key]) for key in ("open", "high", "low", "close"))
            if not 0 < low <= min(opening, closing) <= max(opening, closing) <= high or int(row["volume"]) <= 0:
                raise ValueError(f"{symbol} {day} 日线无效")
            market[day] = opening, closing
        markets[symbol] = market
    calendar = sorted(markets["SH.510300"])
    if calendar != sorted(markets["SZ.159934"]) or len(calendar) != 206 or calendar[0] != WARMUP or calendar[-1] != LAST:
        raise ValueError("真实样本的双市场交易日或日期范围不完整")
    sessions = []
    for index, day in enumerate(calendar):
        available = datetime.combine(day, time(17), SHANGHAI).isoformat()
        market = {}
        for symbol, values in markets.items():
            opening, closing = values[day]
            reference = values[calendar[max(0, index - 1)]][1]
            market[symbol] = {
                "open": str(opening), "close": str(closing), "adjusted": str(closing),
                "reference": str(reference),
                "upper": str((reference * Decimal("1.1")).quantize(TICK, ROUND_HALF_UP)),
                "lower": str((reference * Decimal("0.9")).quantize(TICK, ROUND_HALF_UP)),
                "available": available, "verified": True, "open_verified": True, "tradable": True,
            }
        sessions.append({"day": str(day), "verified": True, "market": market})
    payload = {
        "mode_detail": "真实日线烟测。17:00 为推定发布时点，昨收为近似参考价，双标的日线共同日期用作样本日历。",
        "market_source": "Sina", "input_sha256": checksums, "sessions": sessions,
        "unsupported_actions": [], "listed": LISTED,
        "rules": {symbol: [{"version": f"{symbol}-2026-sample", "start": str(RULE_START), "end": str(LAST),
                            "source": RULE_SOURCES[symbol], "same_day_sell": symbol == "SZ.159934", "lot": 100,
                            "tick": str(TICK), "fee_bps": 3, "min_fee": 500}] for symbol in markets},
    }
    with destination.open("x") as file:
        json.dump(payload, file, ensure_ascii=False)
    return payload


def verify_dual_market(data, output):
    output.mkdir(exist_ok=False)
    snapshot = output / "snapshot.json"
    payload = sample_snapshot(data, snapshot)
    closing = payload["sessions"][-1]["market"]
    output_report = {}
    for strategy in VERSIONS:
        books = [output / f"{strategy}-{run}.db" for run in (1, 2)]
        reports = [run_daily(snapshot, book, strategy, FIRST, LAST) for book in books]
        if reports[0] != reports[1]:
            raise RuntimeError(f"{strategy} 重跑报告不一致")
        read, repeated = map(Ledger, books)
        for table in ("signal", "orders", "fill", "mark"):
            query = f"SELECT * FROM {table} ORDER BY rowid"
            if read.rows(query) != repeated.rows(query):
                raise RuntimeError(f"{strategy} 重跑的 {table} 不一致")
        trades = read.rows("""
             SELECT o.account,o.security,o.side,o.day,f.bar,f.qty,f.price,f.gross,f.fee
             FROM fill f JOIN orders o ON f.order_id=o.id
             ORDER BY f.bar,o.account,o.security
        """)
        if not all(any(trade["account"] == account for trade in trades) for account in ("strategy", "benchmark")):
            raise RuntimeError(f"{strategy} 验收区间没有覆盖策略与基准成交")
        details = {}
        for account in ("strategy", "benchmark"):
            related = [trade for trade in trades if trade["account"] == account]
            balance, holdings = 10_000_000, {}
            for trade in related:
                symbol = trade["security"]
                if trade["side"] == "buy":
                    balance -= trade["gross"] + trade["fee"]
                    holdings[symbol] = holdings.get(symbol, 0) + trade["qty"]
                else:
                    balance += trade["gross"] - trade["fee"]
                    holdings[symbol] = holdings.get(symbol, 0) - trade["qty"]
            market_value = sum(int(100 * qty * Decimal(closing[symbol]["close"])) for symbol, qty in holdings.items())
            net = read.rows("""
                SELECT cash,holdings,receivable FROM mark WHERE account=? AND day=? AND final=1
            """, (account, str(LAST)))[0]
            if (net["cash"], net["holdings"], net["receivable"]) != (balance, market_value, 0):
                raise RuntimeError(f"{strategy} {account} 期末资产与独立计算不一致")
            details[account] = {"fills": len(related), "fees_cents": sum(trade["fee"] for trade in related),
                                "nav_cents": balance + market_value}
        output_report[strategy] = details
    return output_report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify_dual_market(args.samples, args.new_directory), ensure_ascii=False, indent=2))

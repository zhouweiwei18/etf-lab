"""在真实日线和 5 分钟行情共同覆盖的两个交易日验证两种执行模式。"""
import argparse
import hashlib
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from etflab.domain import SHANGHAI, trade_windows, window_starts
from etflab.ledger import Ledger
from etflab.study import run_study
from scripts.dual_market_sample import INPUTS, sample_snapshot
from scripts.probe_market import load_sina_minute

FIRST = date(2026, 12, 8)
LAST = date(2026, 12, 9)


def verify_overlap(directory, output):
    output.mkdir(exist_ok=False)
    payload = sample_snapshot(directory, output / "daily-input.json")
    selected = {str(day): {slot + timedelta(minutes=5) for _, start, end in trade_windows(day)
                           for slot in window_starts(start, end)} for day in (FIRST, LAST)}
    for symbol, name in INPUTS.items():
        raw = (directory / name.replace("-day.csv", "-5m.jsonp")).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        rows = {day: [] for day in selected}
        for bar in load_sina_minute(raw):
            end = datetime.fromisoformat(bar["day"]).replace(tzinfo=SHANGHAI)
            day = end.date().isoformat()
            if day in rows:
                rows[day].append((end, bar))
        for session in payload["sessions"]:
            day = session["day"]
            if day not in rows:
                continue
            market = session["market"][symbol]
            ends = {end for end, _ in rows[day]}
            close = next((bar["close"] for end, bar in rows[day] if end.time() == time(15)), 0)
            if len(rows[day]) != 48 or len(ends) != 48 or not selected[day] <= ends or Decimal(close) != Decimal(market["close"]):
                raise RuntimeError(f"{symbol} {day} 分钟覆盖或收盘校验不一致")
            market.update(reference_verified=True, minutes=[
                {"end": end.isoformat(), "low": bar["low"], "high": bar["high"], "close": bar["close"],
                 "volume": int(bar["volume"]), "status_known": int(bar["volume"]) > 0, "complete": True,
                 "revision": hashlib.sha256(f"{digest}:{end.isoformat()}".encode()).hexdigest()}
                for end, bar in rows[day] if end in selected[day]
            ])
    snapshot = output / "combined.json"
    with snapshot.open("x") as stream:
        json.dump(payload, stream, ensure_ascii=False)
    details = {}
    for name, minute in (("daily", False), ("replay", True)):
        book = output / f"{name}.db"
        report = run_study(snapshot, book, "trend", FIRST, LAST, minute=minute)
        if minute:
            coverage = report["minute_coverage"]
            if any((row["qualified"], row["expected"], row["inferred_input"]) != (12, 12, 12)
                   for row in coverage.values()):
                raise RuntimeError(f"双标的分钟窗口未完整覆盖：{coverage}")
        trades = Ledger(book).rows("""
            SELECT o.account,o.day,o.security,f.qty,f.price,f.bar,f.gross,f.fee
            FROM fill f JOIN orders o ON f.order_id=o.id ORDER BY account,f.bar
        """)
        if not trades or any(row["account"] != "benchmark" for row in trades):
            raise RuntimeError("真实行情短区间应验证未触发趋势开仓和基准买入")
        details[name] = {"mode": report["mode"], "trend_return": report["strategy"]["cumulative_return"],
                         "benchmark_return": report["benchmark"]["cumulative_return"],
                         "trades": trades, "coverage": report.get("minute_coverage")}
    expected = {
        "daily": ("2026-12-08T01:30:00.000000+00:00", "4.063", 24300, 2962),
        "replay": ("2026-12-08T02:00:00.000000+00:00", "4.065", 24300, 2963),
    }
    for name, summary in details.items():
        trades = [tuple(trade[key] for key in ("bar", "price", "qty", "fee")) for trade in summary["trades"]]
        if trades != [expected[name]]:
            raise RuntimeError(f"{name} 的成交时点、价格、份额或费用与样本预期不一致")
    return details


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify_overlap(args.samples, args.new_directory), ensure_ascii=False, indent=2))

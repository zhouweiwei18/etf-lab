"""以新浪 510300 历史日线验证 2026 年 12 月月首日线近似，采用前收盘参考价。"""
import argparse
import csv
import json
from datetime import date, datetime, time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from etflab.domain import SHANGHAI
from etflab.study import run_daily

SYMBOL = "SH.510300"
RULE_SOURCE = "https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml"
START = date(2026, 12, 1)
END = date(2026, 12, 9)


def sample_snapshot(input_file, destination):
    with input_file.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    by_day = {date.fromisoformat(row["date"]): row for row in rows}
    days = sorted(day for day in by_day if date(2026, 11, 30) <= day <= END)
    if days != [date(2026, 11, 30), *(date(2026, 12, n) for n in (1, 2, 3, 4, 7, 8, 9))]:
        raise ValueError("该阶段样本的日线或交易日缺失")
    sessions = []
    for index, day in enumerate(days):
        row = by_day[day]
        # 验收样本的日频参考与到达时间属于历史近似。
        reference = Decimal(by_day[days[index - 1]]["close"] if index else row["close"])
        opening, high, low, close = (Decimal(row[field]) for field in ("open", "high", "low", "close"))
        if not 0 < low <= min(opening, close) <= max(opening, close) <= high or int(row["volume"]) <= 0:
            raise ValueError(f"日线无效 {day}")
        market_row = {
            "open": str(opening), "reference": str(reference), "close": str(close), "adjusted": str(close),
            "upper": str((reference * Decimal("1.1")).quantize(Decimal("0.001"), ROUND_HALF_UP)),
            "lower": str((reference * Decimal("0.9")).quantize(Decimal("0.001"), ROUND_HALF_UP)),
            "available": datetime.combine(day, time(17), SHANGHAI).isoformat(),
            "verified": True, "open_verified": True, "tradable": True,
        }
        sessions.append({"day": str(day), "verified": True, "market": {SYMBOL: market_row}})
    data = {
        "notes": "日线近似现场验收。原始价格来自新浪，发布时点推定为 17:00，盘前参考价按前收盘近似。",
        "sessions": sessions, "unsupported_actions": [],
        "listed": {SYMBOL: "2012-05-28"},
        "rules": {SYMBOL: [{"version": "sh-2026-sample", "start": "2026-07-06", "end": str(END),
                            "source": RULE_SOURCE, "same_day_sell": False, "lot": 100,
                            "tick": "0.001", "fee_bps": 3, "min_fee": 500}]},
    }
    with destination.open("x") as handle:
        json.dump(data, handle, ensure_ascii=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    sample_snapshot(args.data, args.snapshot)
    report = run_daily(args.snapshot, args.ledger, "monthly", START, END)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))

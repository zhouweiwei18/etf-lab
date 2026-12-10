"""用两份新浪历史样本跑独立账本，参考价和到达时间采用历史近似。"""
import argparse
import csv
import hashlib
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from etflab.domain import SHANGHAI, SUPPORTED, Bar, Rule, price_tick
from etflab.ledger import Ledger


RULE_SOURCES = {
    "SH.510300": "https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml",
    "SZ.159934": "https://www.szse.cn/lawrules/rule/trade/current/t20260424_620190.html",
}


def replay(daily_path, minute_path, db_path, day, security="SH.510300"):
    if db_path.exists():
        raise ValueError("请选择新的回放数据库")
    raw = minute_path.read_bytes()
    payload = raw.decode()
    bars = json.loads(payload[payload.index("([") + 1:payload.rindex("])") + 1])
    version = hashlib.sha256(raw).hexdigest()
    with daily_path.open() as file:
        daily = {row["date"]: row for row in csv.DictReader(file)}
    previous = daily[max(key for key in daily if key < str(day))]
    eod = daily[str(day)]
    day_bars = [row for row in bars if row["day"].startswith(str(day))]
    expected_ends = [
        datetime.combine(day, start, SHANGHAI) + timedelta(minutes=5 * index)
        for start in (time(9, 30), time(13)) for index in range(1, 25)
    ]
    observed_ends = [datetime.fromisoformat(row["day"]).replace(tzinfo=SHANGHAI) for row in day_bars]
    if observed_ends != expected_ends or Decimal(day_bars[-1]["close"]) != Decimal(eod["close"]):
        raise ValueError("缺失完整时段或分钟与日线收盘不一致")
    if day not in (date(2026, 12, 8), date(2026, 12, 9)):
        raise ValueError("此验收脚本仅覆盖 2026-12-08 和 2026-12-09 的阶段 A 样本")
    rule = Rule(security, f"{security}-2026-sample", date(2026, 7, 6), day,
                RULE_SOURCES[security], security == "SZ.159934")
    ref = Decimal(previous["close"])
    lower = (ref * Decimal("0.9")).quantize(rule.tick, rounding="ROUND_HALF_UP")
    upper = (ref * Decimal("1.1")).quantize(rule.tick, rounding="ROUND_HALF_UP")
    start = datetime.combine(day, time(10), SHANGHAI)
    end = start + timedelta(minutes=15)
    ledger = Ledger(db_path)
    ledger.initialize()
    account = "historical-smoke"
    ledger.create_account(account, 10_000_000)
    limit = price_tick(ref * Decimal("1.01"), rule.tick, upward=False)
    order = ledger.submit(account, "historical-acceptance", security, "buy", 400,
                          limit, start - timedelta(seconds=1), start, end, rule)
    for directly_observed, candle_end in zip(day_bars, observed_ends):
        candle_start = candle_end - timedelta(minutes=5)
        if not start <= candle_start < end:
            continue
        available = candle_end + timedelta(seconds=5)
        volume = int(directly_observed["volume"])
        # 历史成交量为正视为该样本存在成交。此处不推断在线停牌状态。
        candle = Bar(security, candle_start, candle_end, available,
                     Decimal(directly_observed["low"]), Decimal(directly_observed["high"]),
                     Decimal(directly_observed["close"]), volume, version,
                     lower, upper, status_known=volume > 0)
        ledger.process_bar(account, candle, available, rule)
    ledger.expire(end + timedelta(seconds=31))
    nav = ledger.mark(account, day, {security: Decimal(eod["close"])}, version)
    fills = ledger.rows("SELECT qty,price,gross,fee,bar FROM fill")
    if not fills or not ledger.reconcile(account):
        raise RuntimeError("样本未发生成交或对账失败")
    return {"mode": "历史行情烟测", "source": "Sina", "security": security, "arrival": "推定为结束后五秒",
            "reference_price": str(ref), "order": order, "fills": fills, "nav_cents": nav,
            "snapshot": version}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("daily", type=Path)
    parser.add_argument("minute", type=Path)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("--security", choices=SUPPORTED, default="SH.510300")
    args = parser.parse_args()
    print(json.dumps(replay(args.daily, args.minute, args.ledger, args.day, args.security), ensure_ascii=False))

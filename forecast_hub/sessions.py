"""实时更新使用的交易日历。按上交所与 Nasdaq 年度公告维护，来源见文档中心。"""
from datetime import date, timedelta

from .market_data import NEW_YORK, SHANGHAI

HOLIDAYS = {
    "CN": {
        2026: "0101 0102 0216 0217 0218 0219 0220 0223 0406 0501 0504 0505 0619 0925 1001 1002 1005 1006 1007",
        2027: "0101 0205 0208 0209 0210 0211 0212 0405 0503 0504 0505 0609 0915 1001 1004 1005 1006 1007",
    },
    "US": {
        2026: "0101 0119 0216 0403 0525 0619 0703 0907 1126 1225",
        2027: "0101 0118 0215 0326 0531 0618 0705 0906 1125 1224",
    },
}
EARLY_US = {"2026-11-27", "2026-12-24", "2027-11-26"}


def is_session(market, day):
    holidays = HOLIDAYS[market].get(day.year, "")
    return day.weekday() < 5 and day.strftime("%m%d") not in holidays.split()


def adjacent_session(market, base_day, step):
    day = date.fromisoformat(base_day) + timedelta(days=step)
    while not is_session(market, day):
        day += timedelta(days=step)
    return day.isoformat()


def expected_day(spec, now):
    local = now.astimezone(NEW_YORK if spec.market == "US" else SHANGHAI)
    day = local.date().isoformat()
    if spec.market == "US":
        cutoff = (13, 10) if day in EARLY_US and spec.asset_type == "us_index" else (16, 10)
    else:
        cutoff = (22, 30) if spec.asset_type == "cn_fund" else (15, 5)
    if is_session(spec.market, local.date()) and (local.hour, local.minute) >= cutoff:
        return day
    return adjacent_session(spec.market, day, -1)

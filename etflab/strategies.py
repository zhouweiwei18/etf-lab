from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from types import MappingProxyType

VERSIONS = MappingProxyType({"momentum": "momentum-v1", "trend": "trend-v1", "monthly": "monthly-v1"})
ZERO = Decimal("0")
TARGET = Decimal("0.8")
TOLERANCE = Decimal("0.05")


@dataclass(frozen=True)
class Observation:
    day: date
    available: datetime
    adjusted_close: Decimal


@dataclass(frozen=True)
class Decision:
    weights: dict[str, Decimal]
    reason: str
    budget: int | None = None


def evaluate(strategy, history, listed_since, sessions, index, as_of, current=None,
             previous_target=None, funded_months=(), cash=0):
    """sessions 必须来自已核验的交易日历，至少包含信号日及下一交易日。"""
    if strategy not in VERSIONS:
        raise ValueError("未知策略")
    if index < 0 or index + 1 >= len(sessions):
        raise ValueError("交易日历缺少信号日或下一交易日")
    if not history or set(history) != set(listed_since):
        raise ValueError("标的池与上市日期不一致")
    signal_day, next_day = sessions[index:index + 2]
    security = "SH.510300"

    def closes(symbol, window):
        listed_sessions = [day for day in sessions[:index + 1] if day >= listed_since[symbol]]
        if len(listed_sessions) < window:
            return []
        observable = {}
        for row in history[symbol]:
            if row.day <= signal_day and row.available <= as_of:
                old = observable.get(row.day)
                if old is None or old.available < row.available:
                    observable[row.day] = row
                elif old.available == row.available and old.adjusted_close != row.adjusted_close:
                    return None
        latest = [observable.get(day) for day in listed_sessions[-window:]]
        if any(row is None or row.adjusted_close <= 0 for row in latest):
            return None
        return [row.adjusted_close for row in latest]

    if strategy in ("trend", "monthly") and security not in history:
        raise ValueError("策略需要 510300")
    iso_week = lambda day: day.isocalendar()[:2]
    month = lambda day: (day.year, day.month)
    if strategy == "momentum":
        if iso_week(signal_day) == iso_week(next_day):
            return None
        ranked = []
        eligible = False
        for symbol in sorted(history):
            prices = closes(symbol, 120)
            if prices is None:
                return None
            if prices:
                eligible = True
                gain = prices[-1] / prices[-61] - 1
                if gain > 0 and prices[-1] * 120 > sum(prices):
                    ranked.append((-gain, symbol))
        if not eligible:
            return None
        leader = min(ranked)[1] if ranked else None
        weights = {symbol: TARGET if symbol == leader else ZERO for symbol in history}
        return Decision(weights, "周末动量排序" if leader else "没有符合趋势和动量条件的标的")
    if strategy == "monthly":
        if month(signal_day) == month(next_day) or month(next_day) in funded_months or cash <= 0:
            return None
        if not closes(security, 1):
            return None
        return Decision({}, "月首定投", min(cash, 500_000))
    prices = closes(security, 120)
    if not prices:
        return None
    if prices[-1] * 120 <= sum(prices):
        return Decision({security: ZERO}, "收盘未高于 120 日均线")
    if previous_target == TARGET and current is not None and abs(current - TARGET) <= TOLERANCE:
        return None
    return Decision({security: TARGET}, "收盘高于 120 日均线")

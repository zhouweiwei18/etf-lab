from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
SUPPORTED = ("SH.510300", "SZ.159934")
CENT = Decimal("0.01")
FIVE_MINUTES = timedelta(minutes=5)
BAR_DEADLINE = timedelta(seconds=30)


def cents(amount: Decimal) -> int:
    return int((amount * 100).to_integral_value(rounding=ROUND_HALF_UP))


def price_tick(amount: Decimal, tick: Decimal, upward: bool) -> Decimal:
    rounding = ROUND_CEILING if upward else ROUND_FLOOR
    return (amount / tick).to_integral_value(rounding=rounding) * tick


def local_day(value: datetime) -> date:
    if value.utcoffset() is None:
        raise ValueError("缺少时区")
    return value.astimezone(SHANGHAI).date()


def trade_windows(day):
    for side, start_time in (("sell", time(9, 40)), ("buy", time(10))):
        start = datetime.combine(day, start_time, SHANGHAI)
        yield side, start, start + 3 * FIVE_MINUTES


def window_starts(start, end):
    return tuple(start + step * FIVE_MINUTES for step in range((end - start) // FIVE_MINUTES))


@dataclass(frozen=True)
class Rule:
    security: str
    version: str
    start: date
    end: date
    source: str
    same_day_sell: bool
    lot: int = 100
    tick: Decimal = Decimal("0.001")
    fee_bps: int = 3
    min_fee: int = 500

    def __post_init__(self):
        if (not self.security or not self.version or not self.source
                or self.start > self.end
                or type(self.lot) is not int or self.lot <= 0
                or not self.tick.is_finite() or self.tick <= 0
                or type(self.fee_bps) is not int or self.fee_bps < 0
                or type(self.min_fee) is not int or self.min_fee < 0):
            raise ValueError("交易规则参数无效")

    def applies(self, security: str, day: date) -> bool:
        return self.security == security and self.start <= day <= self.end

    def fee(self, notional: Decimal) -> int:
        return commission(notional, self.fee_bps, self.min_fee)


def commission(notional: Decimal, rate_bps: int, minimum_cents: int) -> int:
    return max(minimum_cents, cents(notional * rate_bps / 10000)) if notional else 0


@dataclass(frozen=True)
class Bar:
    security: str
    start: datetime
    end: datetime
    available: datetime
    low: Decimal
    high: Decimal
    close: Decimal
    volume: int
    revision: str
    lower: Decimal
    upper: Decimal
    status_known: bool
    halted: bool = False
    complete: bool = True

    def eligible(self, now: datetime) -> bool:
        return (
            local_day(self.start) == local_day(self.end)
            and self.end - self.start == FIVE_MINUTES
            and self.end <= self.available <= now <= self.end + BAR_DEADLINE
            and self.complete is True and self.status_known is True and self.halted is False
            and type(self.volume) is int and self.volume > 0
            and all(price.is_finite() for price in (self.low, self.high, self.close, self.lower, self.upper))
            and 0 < self.low <= self.close <= self.high
            and 0 < self.lower <= self.low <= self.high <= self.upper
        )


def first_window_bars(bars, start, end):
    """同一时点出现矛盾的首次合格记录时，整根 Bar 禁止撮合。"""
    expected = set(window_starts(start, end))
    first = {}
    conflicts = set()
    for bar in sorted(bars, key=lambda item: (item.available, item.start, item.security, item.revision)):
        if bar.start not in expected or not bar.eligible(bar.available):
            continue
        key = (bar.security, bar.start)
        previous = first.get(key)
        if previous is None:
            first[key] = bar
        elif bar.available == previous.available and (
            (bar.low, bar.high, bar.close, bar.volume, bar.lower, bar.upper)
            != (previous.low, previous.high, previous.close, previous.volume, previous.lower, previous.upper)
        ):
            conflicts.add(key)
    return [bar for key, bar in first.items() if key not in conflicts]

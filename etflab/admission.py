"""用独立的观测记录验证行情准入，在线撮合不能读取历史推定到达值。"""
from dataclasses import dataclass
from datetime import datetime
from math import ceil

from .domain import SUPPORTED, Bar, first_window_bars, local_day, trade_windows, window_starts


@dataclass(frozen=True)
class Observation:
    bar: Bar
    source: str
    received: datetime
    retention_confirmed: bool
    units_confirmed: bool
    time_confirmed: bool
    interval_confirmed: bool
    inferred: bool = False

    def eligible(self):
        if not self.source or self.inferred or not all((self.retention_confirmed, self.units_confirmed,
                                                        self.time_confirmed, self.interval_confirmed)):
            return False
        local_day(self.received)
        bar = self.bar
        return bar.end <= self.received <= bar.available and bar.eligible(bar.available)


def expected_starts(day):
    return tuple(slot for _, start, end in trade_windows(day) for slot in window_starts(start, end))


def assess(sessions, observations, *, stable=False):
    """sessions 是来自核验日历的连续真实交易日，缺省时保留未验证。"""
    required_days, minimum = (20, 114) if stable else (3, 17)
    if len(sessions) != required_days or sorted(set(sessions)) != sessions:
        return {"status": "unverified", "required_days": required_days, "symbols": {}}
    starts = {start for session in sessions for start in expected_starts(session)}
    by_day = {}
    for item in observations:
        bar = item.bar
        if bar.start in starts and bar.security in SUPPORTED and item.eligible():
            by_day.setdefault(local_day(bar.start), []).append(bar)
    qualified = {
        (bar.security, bar.start): (bar.available - bar.end).total_seconds()
        for day in sessions for _, start, end in trade_windows(day)
        for bar in first_window_bars(by_day.get(day, ()), start, end)
    }
    metrics = {}
    for security in SUPPORTED:
        delays = sorted(qualified[(security, start)] for start in starts if (security, start) in qualified)
        p95 = delays[ceil(0.95 * len(delays)) - 1] if delays else None
        metrics[security] = {"expected": len(starts), "qualified": len(delays),
                             "p95_seconds": p95, "pass": len(delays) >= minimum and p95 <= 25,
                             "unqualified_starts": [start.isoformat() for start in sorted(starts)
                                                    if (security, start) not in qualified]}
    return {"status": "pass" if all(item["pass"] for item in metrics.values()) else "fail",
            "required_days": required_days, "symbols": metrics}

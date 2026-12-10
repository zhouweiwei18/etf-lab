import unittest
from datetime import date, datetime, time, timedelta
from decimal import Decimal as D

from etflab.domain import SHANGHAI
from etflab.strategies import Observation, evaluate


class StrategyTests(unittest.TestCase):
    def test_momentum_lookahead_and_trend_equality(self):
        start = date(2026, 1, 5)
        sessions = [start + timedelta(days=i) for i in range(200) if (start + timedelta(days=i)).weekday() < 5]
        sessions = sessions[:121]
        signal = sessions[119]
        as_of = datetime.combine(signal, time(18), SHANGHAI)
        sh, sz = ("SH.510300", "SZ.159934")
        histories = {}
        for symbol, close in [(sh, D("112")), (sz, D("108"))]:
            histories[symbol] = [Observation(day, datetime.combine(day, time(17), SHANGHAI),
                                             close if day == signal else D("100")) for day in sessions[:-1]]
        listed = {sh: start, sz: start}
        self.assertEqual(evaluate("momentum", histories, listed, sessions, 119, as_of).weights,
                         {sh: D("0.8"), sz: D("0")})
        histories[sz].append(Observation(signal, as_of + timedelta(seconds=1), D("200")))
        self.assertEqual(evaluate("momentum", histories, listed, sessions, 119, as_of).weights[sh], D("0.8"))
        histories[sh][-1] = Observation(signal, as_of, D("100"))
        self.assertEqual(evaluate("trend", histories, listed, sessions, 119, as_of).weights[sh], D("0"))
        histories[sh].pop(60)
        self.assertIsNone(evaluate("trend", histories, listed, sessions, 119, as_of))

    def test_monthly_uses_next_calendar_session_and_caps_cash(self):
        before, after = date(2026, 4, 30), date(2026, 5, 6)
        now = datetime.combine(before, time(18), SHANGHAI)
        symbol = "SH.510300"
        inputs = ({symbol: [Observation(before, now, D("10"))]}, {symbol: before}, [before, after], 0, now)
        self.assertEqual(evaluate("monthly", *inputs, cash=600_000).budget, 500_000)
        self.assertEqual(evaluate("monthly", *inputs, cash=42_500).budget, 42_500)
        self.assertIsNone(evaluate("monthly", *inputs, cash=42_500, funded_months={(2026, 5)}))

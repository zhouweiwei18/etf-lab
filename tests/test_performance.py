import unittest

from etflab.performance import performance


class PerformanceTest(unittest.TestCase):
    def test_final_marks_and_metrics(self):
        marks = [
            dict(day="2026-12-07", cash=7500, holdings=3000, receivable=500, final=1),
            dict(day="2026-12-08", cash=7500, holdings=2300, receivable=100, final=1),
            dict(day="2026-12-09", cash=8000, holdings=2300, receivable=0, final=0),
        ]
        fills = [dict(pnl=None, qty=100, fee=500, gross=1000)]
        days = [mark["day"] for mark in marks]
        result = performance(marks, days, 10000, fills, 200)
        self.assertAlmostEqual(result["cumulative_return"], -0.01)
        self.assertEqual(result["last_final_date"], "2026-12-08")
        self.assertAlmostEqual(result["maximum_drawdown"], 0.1)
        self.assertEqual(result["fill_rate"], 0.5)
        self.assertEqual(result["fees_cents"], 500)
        self.assertEqual(result["missing"], ["2026-12-09"])
        self.assertIsNone(result["sharpe"])
        self.assertIsNone(result["annualized_return"])
        self.assertIsNotNone(performance(marks[:2], days[:2], 10000, fills, 200)["sharpe"])

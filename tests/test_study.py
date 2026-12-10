import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from etflab.ledger import Ledger
from etflab.study import run_daily, run_study


class DailyStudyTest(unittest.TestCase):
    def test_month_end_to_next_open_and_parallel_benchmark(self):
        symbol = "SH.510300"
        sessions = []
        for day, close in [("2026-04-30", "10"), ("2026-05-06", "10.20"), ("2026-05-07", "10.30")]:
            sessions.append({
                "day": day, "verified": True, "market": {symbol: {
                    "open": "10", "open_verified": True, "tradable": True,
                    "reference": "10", "lower": "9", "upper": "11",
                    "close": close, "adjusted": close, "verified": True, "available": day + "T16:00:00+08:00",
                }},
            })
        payload = {
            "listed": {symbol: "2012-05-28"}, "unsupported_actions": [], "sessions": sessions,
            "rules": {symbol: [{"version": "test", "start": "2026-01-01", "end": "2026-12-31",
                                "source": "合成", "same_day_sell": False, "lot": 100, "tick": "0.001",
                                "fee_bps": 3, "min_fee": 500}]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            file = folder / "frozen.json"
            file.write_text(json.dumps(payload))
            database = folder / "study.db"
            result = run_daily(file, database, "monthly", date(2026, 5, 6), date(2026, 5, 7))
            replay = run_daily(file, folder / "repeat.db", "monthly", date(2026, 5, 6), date(2026, 5, 7))
            self.assertEqual(result, replay)
            self.assertEqual(result["strategy"]["final_days"], 2)
            self.assertEqual(result["strategy"]["fees_cents"], 500)
            ledger = Ledger(database)
            expected_at = "2026-05-06T01:30:00.000000+00:00"
            self.assertEqual(ledger.rows("""
                SELECT o.account,f.qty,f.price,f.bar FROM fill f JOIN orders o ON f.order_id=o.id ORDER BY o.account
            """), [{"account": "benchmark", "qty": 9800, "price": "10.005", "bar": expected_at},
                   {"account": "strategy", "qty": 400, "price": "10.005", "bar": expected_at}])
            self.assertEqual(ledger.rows("SELECT count(*) n FROM signal"), [{"n": 1}])
            sessions[1]["market"][symbol]["open_available"] = "2026-05-06T15:00:00+08:00"
            file.write_text(json.dumps(payload))
            delayed = folder / "delayed.db"
            run_daily(file, delayed, "monthly", date(2026, 5, 6), date(2026, 5, 7))
            self.assertEqual(Ledger(delayed).rows("SELECT * FROM fill"), [])
            sessions[1]["market"][symbol].update(reference_verified=True, minutes=[
                {"end": "2026-05-06T10:05:00+08:00", "low": "9.99", "high": "10.01",
                 "close": "10", "volume": 40000, "status_known": True, "complete": True}
            ])
            file.write_text(json.dumps(payload))
            database = folder / "replay.db"
            result = run_study(file, database, "monthly", date(2026, 5, 6), date(2026, 5, 7), minute=True)
            self.assertEqual(result["strategy"]["fill_rate"], 1.0)
            coverage = result["minute_coverage"][symbol]
            self.assertEqual((coverage["expected"], coverage["qualified"], coverage["inferred_input"]), (12, 1, 1))
            self.assertIn("2026-05-06T10:05:00+08:00", coverage["missing_or_unusable"])
            self.assertEqual(Ledger(database).rows("SELECT qty,bar FROM fill ORDER BY order_id"),
                             [{"qty": 400, "bar": "2026-05-06T02:00:00.000000+00:00"}] * 2)

            first, = sessions[1]["market"][symbol]["minutes"]
            sessions[1]["market"][symbol]["minutes"].extend([
                {**first, "close": "10.003", "revision": "conflict-at-same-time"},
                {**first, "end": "2026-05-06T10:06:00+08:00", "revision": "off-grid"},
                {**first, "end": "2026-05-06T10:10:00+08:00", "status_known": "false", "revision": "unknown"},
                {**first, "end": "2026-05-06T10:15:00+08:00", "revision": "first-qualified"},
                {**first, "end": "2026-05-06T10:15:00+08:00", "close": "10.001",
                 "available": "2026-05-06T10:15:06+08:00", "revision": "later-correction"},
            ])
            file.write_text(json.dumps(payload))
            with_conflict = folder / "with-conflict.db"
            result = run_study(file, with_conflict, "monthly", date(2026, 5, 6), date(2026, 5, 7), minute=True)
            self.assertEqual(result["minute_coverage"][symbol]["qualified"], 1)
            self.assertEqual(Ledger(with_conflict).rows("SELECT DISTINCT revision FROM fill"),
                             [{"revision": "first-qualified"}])

    def test_dividend_from_before_the_study_does_not_credit_a_new_account(self):
        symbol = "SH.510300"
        sessions = []
        for day, stage in (("2026-01-16", "registered"), ("2026-01-19", "receivable"),
                           ("2026-01-27", "paid")):
            sessions.append({"day": day, "verified": True, "market": {}, "cash_events": [
                {"id": "div", "security": symbol, "stage": stage, "per_share": "0.123"}
            ]})
        payload = {"listed": {symbol: "2012-05-28"}, "rules": {}, "unsupported_actions": [], "sessions": sessions}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            file = folder / "frozen.json"
            for minute in (False, True):
                file.write_text(json.dumps(payload))
                database = folder / f"known-registration-{minute}.db"
                run_study(file, database, "monthly", date(2026, 1, 19), date(2026, 1, 27), minute=minute)
                self.assertEqual(Ledger(database).rows("SELECT * FROM entitlement"), [])
            payload["sessions"] = sessions[1:]
            file.write_text(json.dumps(payload))
            database = folder / "snapshot-starts-after-registration.db"
            run_daily(file, database, "monthly", date(2026, 1, 19), date(2026, 1, 27))
            self.assertEqual(Ledger(database).rows("SELECT * FROM entitlement"), [])

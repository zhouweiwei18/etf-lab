import json
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from etflab.admission import expected_starts
from etflab.domain import SHANGHAI, SUPPORTED, Rule
from etflab.ledger import Ledger
from etflab.online import process_day
from etflab.service import apply_commands, enqueue

SOURCE = "测试专用来源"
SH, SZ = SUPPORTED


def quote(symbol, start, lag=5):
    end = start + timedelta(minutes=5)
    return {"security": symbol, "source": SOURCE, "start": start.isoformat(),
            "end": end.isoformat(), "received": (end + timedelta(seconds=1)).isoformat(),
            "available": (end + timedelta(seconds=lag)).isoformat(), "close": "10", "low": "9.9",
            "high": "10.1", "lower": "9", "upper": "11", "volume": 40000, "revision": "fixture",
            "status_known": True, "halted": False, "complete": True, "time_confirmed": True,
            "retention_confirmed": True, "units_confirmed": True, "interval_confirmed": True,
            "inferred": False}


class OnlineTest(unittest.TestCase):
    def test_inactive_holdings_settle_and_a_broken_account_does_not_block_others(self):
        days = [date(2026, 12, n) for n in (3, 4, 7, 8, 9, 10, 11, 14)]
        buy, record, ex, paid = days[3:7]

        def at(day, hour, minute=0):
            return datetime.combine(day, time(hour, minute), SHANGHAI)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            for name, security in (("a-paused", SH), ("b-broken", SZ), ("c-stopped", SH), ("z-healthy", SH)):
                enqueue(ledger, name, "create", {"strategy": "monthly", "cash": 10_000_000})
                apply_commands(ledger)
                rule = Rule(security, "fixture", days[0], days[-1], SOURCE, False)
                ledger.submit(name, "fixture", security, "buy", 100, Decimal("10.1"),
                              at(buy, 9, 29), at(buy, 9, 30), at(buy, 9, 35), rule)
                ledger.process_open(name, security, Decimal("10"), Decimal("9"), Decimal("11"),
                                    True, False, at(buy, 9, 30), "fixture", rule)
            enqueue(ledger, "a-paused", "pause")
            enqueue(ledger, "c-stopped", "stop")
            apply_commands(ledger)
            manifest = {"source": SOURCE, "calendar_source": "测试", "calendar": list(map(str, days)),
                        "listed": {symbol: "2012-05-28" for symbol in SUPPORTED},
                        "admission_sessions": list(map(str, days[:3])),
                        "admission": [quote(symbol, start) for day in days[:3] for symbol in SUPPORTED
                                      for start in expected_starts(day)],
                        "rules": {symbol: [{"verified": True, "source": SOURCE, "version": "fixture",
                                            "start": str(days[0]), "end": str(days[-1]), "same_day_sell": False,
                                            "lot": 100, "tick": "0.001", "fee_bps": 3, "min_fee": 500}]
                                  for symbol in SUPPORTED}, "days": {}}
            for day, stage in ((record, "registered"), (ex, "receivable"), (paid, "paid")):
                event = {"id": "div", "security": SH, "stage": stage, "verified": True,
                         "per_share": "0.12", "effective": at(day, 15, 30).isoformat()}
                row = {"verified": True, "close": "10", "adjusted": "10", "available": at(day, 15, 30).isoformat()}
                manifest["days"][str(day)] = {"equity_verified": True, "version": "fixture",
                                             "daily": {symbol: row for symbol in SUPPORTED}, "cash_events": [event]}
                if day == ex:
                    manifest["days"][str(day)]["cash_events"].append({**event, "id": "unregistered", "security": SZ})
            (root / "online-feed.json").write_text(json.dumps(manifest))
            process_day(root, ledger, at(record, 16))
            self.assertEqual(ledger.rows("""
                SELECT account,qty FROM entitlement WHERE account IN ('a-paused','c-stopped') ORDER BY account
            """), [{"account": "a-paused", "qty": 100}, {"account": "c-stopped", "qty": 100}])
            enqueue(ledger, "a-paused", "resume")
            apply_commands(ledger)
            process_day(root, ledger, at(ex, 16))
            self.assertEqual(ledger.rows("""
                SELECT account,receivable FROM mark WHERE day=? AND final=1 ORDER BY account
            """, (str(ex),)), [{"account": name, "receivable": 1200}
                               for name in ("a-paused", "c-stopped", "z-healthy")])
            self.assertEqual(ledger.rows("SELECT instance FROM operation WHERE kind='settlement'"),
                             [{"instance": "b-broken"}])
            for _ in range(2):
                process_day(root, ledger, at(paid, 16))
            self.assertEqual(ledger.rows("""
                SELECT account,amount FROM cashflow WHERE event='dividend:div' ORDER BY account
            """), [{"account": "a-paused", "amount": 1200}, {"account": "b-broken", "amount": 0},
                   {"account": "c-stopped", "amount": 1200}, {"account": "z-healthy", "amount": 1200}])
            self.assertEqual(ledger.rows("SELECT 1 FROM signal WHERE account='c-stopped'"), [])

    def test_gate_and_freshness_control_ledger(self):
        days = [date(2026, 12, n) for n in (7, 8, 9, 10, 11)]
        day = days[3]
        starts = expected_starts(day)

        def tick(hour, minute, second=0):
            return datetime.combine(day, time(hour, minute, second), SHANGHAI)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            ledger.create_account("demo", 10_000_000)
            with ledger.transaction() as db:
                db.execute("UPDATE account SET strategy='monthly'")
                db.execute("INSERT INTO signal VALUES(?,?,?,?,?)", ("demo:previous", "demo", str(days[2]),
                    "monthly-v1", json.dumps({"weights": {}, "reason": "模拟输入", "budget": 500000,
                                              "prices": {SH:"10", SZ:"10"}, "nav": 10000000})))
            root_file = root / "online-feed.json"
            rules = {key: [{"verified": True, "source": SOURCE, "version": "fixture",
                           "start": str(days[0]), "end": str(days[-1]), "same_day_sell": key == SZ,
                           "lot": 100, "tick": "0.001", "fee_bps": 3, "min_fee": 500}]
                     for key in SUPPORTED}
            ref = {"verified": True, "source": SOURCE, "available": tick(9, 0).isoformat(),
                   "active": True, "reference": "10", "lower": "9", "upper": "11"}
            fixture = {"source": SOURCE, "calendar_source": "测试交易日历",
                       "calendar": [str(item) for item in days],
                       "admission_sessions": [str(item) for item in days[:3]], "admission": [],
                       "rules": rules, "days": {str(day): {"references": {SH: ref, SZ: ref}, "minutes": [
                           quote(SH, starts[3]), quote(SH, starts[4]), quote(SH, starts[5], lag=31)
                       ]}}}
            root_file.write_text(json.dumps(fixture))
            process_day(root, ledger, tick(9, 59, 30))
            self.assertEqual(ledger.rows("SELECT * FROM orders"), [])
            fixture["admission"] = [quote(symbol, start) for symbol in SUPPORTED
                                    for test_day in days[:3] for start in expected_starts(test_day)]
            fixture["days"][str(day)]["minutes"].extend([
                quote(SH, tick(10, 1)),
                {**quote(SH, starts[4], lag=4), "upper": "12", "revision": "wrong-limit"},
            ])
            root_file.write_text(json.dumps(fixture))
            process_day(root, ledger, tick(9, 59, 31))
            self.assertEqual(ledger.rows("SELECT state FROM orders WHERE account='demo'"), [{"state": "pending"}])
            benchmark = ledger.rows("SELECT benchmark FROM online_benchmark WHERE account='demo'")[0]["benchmark"]
            self.assertEqual(ledger.rows("SELECT state FROM orders WHERE account=?", (benchmark,)), [{"state": "pending"}])
            process_day(root, ledger, tick(10, 5, 31))
            self.assertEqual(ledger.rows("SELECT * FROM fill"), [])
            process_day(root, ledger, tick(10, 6, 6))
            self.assertEqual(ledger.rows("SELECT * FROM fill"), [])
            process_day(root, ledger, tick(10, 10, 6))
            process_day(root, ledger, tick(10, 10, 7))
            process_day(root, ledger, tick(10, 15, 31))
            self.assertEqual(ledger.rows("""
                SELECT o.account,f.qty,f.fee FROM fill f JOIN orders o ON f.order_id=o.id ORDER BY o.account
            """), [{"account": benchmark, "qty": 400, "fee": 500}, {"account": "demo", "qty": 400, "fee": 500}])
            coverage = {row["slot"]: row["result"] for row in ledger.rows(
                "SELECT slot,result FROM operation WHERE kind='window'")}
            self.assertEqual(coverage[f"{SH} 10:05"], "已在时限内消费")
            self.assertEqual(ledger.rows("SELECT DISTINCT revision FROM fill"), [{"revision": "fixture"}])
            self.assertIn("未在时限内消费", coverage[f"{SH} 10:00"])
            self.assertIn("无合格行情", coverage[f"{SH} 10:10"])

    def test_acceptance_trial_uses_prior_close_and_one_board_lot(self):
        from etflab.online import TRIAL_VERSION, arm_trial

        days = [date(2026, 12, day) for day in (7, 8, 9, 10, 11, 14)]
        previous, execution, following = days[2:5]

        def at(day, hour, minute, second=0):
            return datetime.combine(day, time(hour, minute, second), SHANGHAI)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            refs = {symbol: {"verified": True, "source": SOURCE, "available": at(execution, 9, 0).isoformat(),
                             "active": True, "reference": "10", "lower": "9", "upper": "11"}
                    for symbol in SUPPORTED}
            rules = {symbol: [{"verified": True, "source": SOURCE, "version": "fixture",
                               "start": str(days[0]), "end": str(days[-1]), "same_day_sell": symbol == SZ,
                               "lot": 100, "tick": "0.001", "fee_bps": 3, "min_fee": 500}]
                     for symbol in SUPPORTED}
            manifest = root / "online-feed.json"
            fixture = {
                "source": SOURCE, "calendar_source": "合成日历", "calendar": [str(day) for day in days],
                "admission_sessions": [str(day) for day in days[:3]], "admission": [],
                "rules": rules, "days": {
                    str(previous): {"equity_verified": True, "version": "fixture-close", "daily": {
                        symbol: {"verified": True, "close": "10", "available": at(previous, 16, 0).isoformat()}
                        for symbol in SUPPORTED}},
                    str(execution): {"references": refs, "minutes": [
                        quote(SH, at(execution, 10, 0), lag=31), quote(SH, at(execution, 10, 5))]},
                    str(following): {"references": refs, "minutes": [quote(SH, at(following, 10, 5))]},
                },
            }
            manifest.write_text(json.dumps(fixture))
            with self.assertRaisesRegex(ValueError, "未来"):
                arm_trial(root, ledger, previous, at(previous, 12, 0))
            name = arm_trial(root, ledger, execution, at(previous, 12, 0))
            self.assertEqual(arm_trial(root, ledger, execution, at(previous, 12, 1)), name)
            process_day(root, ledger, at(previous, 16, 0))
            self.assertFalse(ledger.rows("SELECT * FROM signal"))
            fixture["admission"] = [quote(symbol, start) for symbol in SUPPORTED for day in days[:3]
                                    for start in expected_starts(day)]
            manifest.write_text(json.dumps(fixture))
            process_day(root, ledger, at(previous, 16, 1))
            self.assertEqual(ledger.rows("SELECT version FROM signal"), [{"version": TRIAL_VERSION}])
            process_day(root, ledger, at(execution, 9, 59, 30))
            process_day(root, ledger, at(execution, 10, 5, 31))
            self.assertFalse(ledger.rows("SELECT * FROM fill"))
            process_day(root, ledger, at(execution, 10, 10, 5))
            process_day(root, ledger, at(execution, 10, 10, 6))
            process_day(root, ledger, at(following, 10, 10, 6))
            self.assertEqual(ledger.rows("SELECT qty,security,state FROM orders"),
                             [{"qty": 100, "security": SH, "state": "filled"}])
            self.assertEqual(ledger.rows("SELECT qty,fee FROM fill"), [{"qty": 100, "fee": 500}])
            self.assertFalse(ledger.rows("SELECT * FROM online_benchmark"))

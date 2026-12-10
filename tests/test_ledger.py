import json
import signal
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal as D
from pathlib import Path

from etflab.domain import SHANGHAI, Bar, Rule
from etflab.ledger import Ledger

DAY = date(2026, 12, 8)
SH = "SH.510300"
SZ = "SZ.159934"


def at(hour, minute, second=0, day=DAY):
    return datetime.combine(day, time(hour, minute, second), SHANGHAI)


def sample(security=SH, start=None):
    start = start or at(10, 0)
    end = start + timedelta(minutes=5)
    return Bar(security, start, end, end + timedelta(seconds=5), D("9.9"), D("10.1"),
               D("10"), 40000, "sample:v1", D("9"), D("11"), True)


def rules(security):
    return Rule(security, "test", DAY, DAY + timedelta(days=10), "合成", security == SZ)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Ledger(Path(self.temp.name) / "ledger.db")
        self.ledger.initialize()
        self.ledger.create_account("A", 2_000_000)

    def submit(self, security=SH, side="buy", qty=1000, effective=None, day=DAY, signal="signal"):
        start = at(10, 0, day=day) if side == "buy" else at(9, 40, day=day)
        return self.ledger.submit("A", signal, security, side, qty, D("10.100") if side == "buy" else D("9.900"),
                                  effective or start - timedelta(seconds=1),
                                  start, start + timedelta(minutes=15), rules(security))

    def match(self, bar=None, **kwargs):
        bar = bar or sample()
        return self.ledger.process_bar("A", bar, bar.available, rules(bar.security),
                                       slippage_bps=0, **kwargs)

    def cash(self):
        return self.ledger.rows("SELECT cash FROM account WHERE id='A'")[0]["cash"]

    def order(self, tag):
        return self.ledger.rows("SELECT * FROM orders WHERE id=?", (tag,))[0]

    def test_partial_cancel_and_fees(self):
        order = self.submit()
        self.assertEqual(self.order(order)["frozen"], 1_010_500)
        self.assertEqual(self.match(), 400)
        self.assertEqual(self.cash(), 1_599_500)
        self.assertEqual(self.order(order)["frozen"], 606_000)
        self.assertEqual(self.cash() - self.order(order)["frozen"], 993_500)
        self.ledger.cancel("A", order)
        self.assertEqual(self.order(order)["frozen"], 0)
        self.assertEqual(self.order(order)["state"], "cancelled")
        self.assertEqual(self.ledger.rows("SELECT qty FROM lot"), [{"qty": 400}])
        self.assertTrue(self.ledger.reconcile("A"))

    def test_delayed_valuation_uses_prior_positions_and_cash(self):
        self.submit(qty=400)
        self.assertEqual(self.match(), 400)
        self.assertIsNone(self.ledger.mark("A", DAY, {}, "pending", False, preserve_equity=True))
        second = DAY + timedelta(days=1)
        self.submit(qty=400, signal="next-day", day=second)
        self.assertEqual(self.match(sample(start=at(10, 0, day=second))), 400)
        self.assertTrue(self.ledger.finalize_delayed_mark("A", DAY, {SH: D("10.100")}, "confirmed"))
        self.assertEqual(self.ledger.rows("SELECT cash,holdings,receivable,final,input FROM mark"),
                         [{"cash": 1599500, "holdings": 404000, "receivable": 0,
                           "final": 1, "input": "confirmed"}])
        self.assertFalse(self.ledger.finalize_delayed_mark("A", DAY, {SH: D("11")}, "revision"))
        self.assertIsNone(self.ledger.mark("A", second, {}, "equity-unverified", False))
        self.assertFalse(self.ledger.finalize_delayed_mark("A", second, {SH: D("10")}, "close-only"))
        self.assertEqual(self.ledger.rows("SELECT COUNT(*) AS n FROM fill"), [{"n": 2}])

    def test_nearly_full_buy_uses_own_reserve(self):
        with self.ledger.transaction() as db:
            db.execute("UPDATE account SET cash=1010500, initial_cash=1010500")
            db.execute("UPDATE cashflow SET amount=1010500")
        self.submit()
        with self.ledger.transaction() as db:
            self.assertEqual(self.ledger.available(db, "A"), 0)
        self.assertEqual(self.match(), 400)
        self.assertTrue(self.ledger.reconcile("A"))

    def test_order_cumulative_commission(self):
        with self.ledger.transaction() as db:
            db.execute("UPDATE account SET cash=3000000, initial_cash=3000000")
            db.execute("UPDATE cashflow SET amount=3000000")
        order = self.submit(qty=2000)
        first = replace(sample(), volume=100000)
        second = replace(sample(start=at(10, 5)), volume=100000)
        self.assertEqual(self.match(first), 1000)
        self.assertEqual(self.match(second), 1000)
        self.assertEqual(self.match(second), 0)
        self.assertEqual(self.order(order)["fee"], 600)
        self.assertEqual(self.ledger.rows("SELECT fee FROM fill ORDER BY bar"), [{"fee": 500}, {"fee": 100}])

    def test_bar_capacity_is_shared_inside_execution(self):
        first = self.submit(qty=300)
        with self.ledger.transaction() as db:
            db.execute("""
                INSERT INTO orders(id,account,signal,security,day,side,qty,remaining,price,
                                   effective,window_start,window_end,rule,frozen,state)
                SELECT ?,account,?,security,day,side,qty,remaining,price,
                       effective,window_start,window_end,rule,frozen,state FROM orders WHERE id=?
            """, ("zz-second", "second-signal", first))
        self.assertEqual(self.match(), 400)
        self.assertEqual(self.ledger.rows("SELECT order_id,qty FROM fill ORDER BY order_id"),
                         [{"order_id": first, "qty": 300}, {"order_id": "zz-second", "qty": 100}])
        self.assertEqual(self.match(replace(sample(), revision="sample:v2")), 0)

    def test_restart_and_revision(self):
        self.submit()
        bar = sample()
        def interrupt():
            raise RuntimeError("模拟提交前退出")
        with self.assertRaisesRegex(RuntimeError, "提交前"):
            self.match(before_commit=interrupt)
        self.ledger = Ledger(self.ledger.path)
        self.assertEqual(self.cash(), 2_000_000)
        self.assertEqual(self.ledger.process_bar("A", bar, bar.end + timedelta(seconds=31), rules(SH)), 0)
        self.assertEqual(self.match(), 400)
        self.ledger = Ledger(self.ledger.path)
        self.assertEqual(self.match(replace(bar, revision="sample:v2")), 0)
        self.assertEqual(self.ledger.rows("SELECT fee FROM fill"), [{"fee": 500}])

    def test_process_killed_on_either_side_of_commit(self):
        child = """
import os
import signal
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_ledger import Ledger, SH, rules, sample

ledger = Ledger(Path(sys.argv[2]))
mode = sys.argv[3]
bar = sample()
def terminate():
    os.kill(os.getpid(), signal.SIGKILL)
ledger.process_bar("A", bar, bar.available, rules(SH), slippage_bps=0,
                   before_commit=terminate if mode == "before" else None)
terminate()
"""
        start = at(10, 0)
        for stage, delay, expected_retry in (("before", 5, 400), ("before", 31, 0), ("after", 5, 0)):
            with self.subTest(stage=stage, delay=delay), tempfile.TemporaryDirectory() as tmp:
                book = Ledger(Path(tmp) / "ledger.db")
                book.initialize()
                book.create_account("A", 2_000_000)
                order = book.submit("A", "signal", SH, "buy", 1000, D("10.100"), start, start,
                                    start + timedelta(minutes=15), rules(SH))
                outcome = subprocess.run([sys.executable, "-c", child, str(Path(__file__).resolve().parent),
                                          str(book.path), stage], capture_output=True, timeout=8)
                self.assertEqual(outcome.returncode, -signal.SIGKILL, outcome.stderr.decode())
                reopened = Ledger(book.path)
                committed = stage == "after"
                self.assertEqual(reopened.rows("SELECT cash FROM account")[0]["cash"],
                                 1_599_500 if committed else 2_000_000)
                self.assertTrue(reopened.reconcile("A"))
                bar = sample()
                now = bar.end + timedelta(seconds=delay)
                self.assertEqual(reopened.process_bar("A", replace(bar, revision="recovered"), now, rules(SH), 0),
                                 expected_retry)
                filled = committed or expected_retry
                self.assertEqual(reopened.rows("SELECT qty,fee FROM fill"),
                                 [{"qty": 400, "fee": 500}] if filled else [])
                self.assertEqual(reopened.rows("SELECT frozen FROM orders WHERE id=?", (order,))[0]["frozen"],
                                 606_000 if filled else 1_010_500)
                self.assertTrue(reopened.reconcile("A"))

    def test_reconciliation_freezes_and_records_precise_differences(self):
        self.submit()
        self.assertEqual(self.match(), 400)
        with self.ledger.transaction() as db:
            db.execute("UPDATE account SET cash=cash+1")
            db.execute("UPDATE lot SET qty=qty-1")
            db.execute("UPDATE orders SET frozen=frozen+1")
            db.execute("UPDATE consumption SET used=used+1")
        self.assertFalse(self.ledger.reconcile("A"))
        self.assertEqual(self.ledger.rows("SELECT state FROM account"), [{"state": "frozen"}])
        log = self.ledger.rows("SELECT account,differences FROM reconcile_issue")
        data = {item["项目"]: (item["账本"], item["应有"]) for item in json.loads(log[0]["differences"])}
        self.assertEqual(data, {"现金与流水": (1_599_501, 1_599_500), "持仓份额": (399, 400),
                                "Bar 消费进度": (401, 400), "冻结资金": (606_001, 606_000)})
        self.assertEqual(self.match(sample(start=at(10, 5))), 0)
        self.assertFalse(self.ledger.reconcile("A"))
        self.assertEqual(self.ledger.rows("SELECT COUNT(*) AS n FROM reconcile_issue"), [{"n": 1}])

    def test_partial_fills_keep_the_commission_snapshot(self):
        with self.ledger.transaction() as db:
            db.execute("UPDATE account SET cash=3000000, initial_cash=3000000")
            db.execute("UPDATE cashflow SET amount=3000000")
        order = self.submit(qty=2000)
        self.assertEqual(self.match(replace(sample(), volume=100000)), 1000)
        later = replace(sample(start=at(10, 5)), volume=100000)
        revised_rule = replace(rules(SH), fee_bps=1)
        self.assertEqual(self.ledger.process_bar("A", later, later.available, revised_rule, 0), 1000)
        self.assertEqual(self.order(order)["fee"], 600)
        self.assertTrue(self.ledger.reconcile("A"))

    def test_window_and_unknown_status(self):
        self.submit(effective=at(10, 0, 10))
        self.assertEqual(self.match(), 0)
        bar = sample(start=at(10, 5))
        self.assertEqual(self.match(replace(bar, status_known=False)), 0)
        self.assertEqual(self.match(bar), 400)
        locked = replace(sample(start=at(10, 10)), low=D("11"), close=D("11"), high=D("11"))
        self.assertEqual(self.match(locked), 0)

    def test_daily_open_executes_without_volume_and_is_idempotent(self):
        self.submit(qty=400)
        def execute(opening, source_status=True):
            return self.ledger.process_open("A", SH, opening, D("9"), D("11"), source_status,
                                            False, at(10, 0), "open:v1", rules(SH))
        self.assertEqual(execute(D("10"), False), 0)
        self.assertEqual(execute(D("10")), 400)
        self.assertEqual(execute(D("10")), 0)
        self.assertEqual(self.ledger.rows("SELECT qty,price,fee FROM fill"),
                         [{"qty": 400, "price": "10.005", "fee": 500}])

    def test_round_trip_and_backup(self):
        for security in (SH, SZ):
            self.submit(security, qty=400)
            self.match(sample(security))
        self.assertEqual(self.order(self.submit(SH, "sell", 400))["state"], "rejected")
        self.assertEqual(self.order(self.submit(SZ, "sell", 400))["state"], "pending")
        with self.ledger.transaction() as db:
            self.assertEqual(sum(row["free"] for row in self.ledger._sellable(db, "A", SZ, DAY, rules(SZ))), 0)
        next_day = DAY + timedelta(days=1)
        order = self.submit(SH, "sell", 400, day=next_day, signal="next-day")
        self.assertEqual(self.order(order)["state"], "pending")
        self.assertEqual(self.match(sample(start=at(9, 40, day=next_day))), 400)
        backup = self.ledger.path.with_name("copy.db")
        self.ledger.backup(backup)
        self.assertEqual(Ledger(backup).rows("SELECT * FROM fill"), self.ledger.rows("SELECT * FROM fill"))

    def test_dividend_receivable_and_payment(self):
        self.submit()
        self.match()
        previous = self.ledger.mark("A", DAY, {SH: D("10")}, "old")
        self.ledger.dividend("A", "div1", SH, "registered", D("0.2"))
        self.ledger.dividend("A", "div1", SH, "receivable", D("0.2"))
        self.assertEqual(self.cash(), 1_599_500)
        self.assertEqual(self.ledger.mark("A", DAY + timedelta(days=1), {SH: D("9.8")}, "ex"), previous)
        for _ in range(2):
            self.ledger.dividend("A", "div1", SH, "paid", D("0.2"))
        self.assertEqual(self.cash(), 1_607_500)
        self.assertEqual(self.ledger.mark("A", DAY + timedelta(days=2), {SH: D("9.8")}, "paid"), previous)
        self.assertEqual(self.ledger.mark("A", DAY, {SH: D("99")}, "late-revision"), previous)
        self.assertTrue(self.ledger.reconcile("A"))


if __name__ == "__main__":
    unittest.main()

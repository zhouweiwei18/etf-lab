import tempfile
import unittest
from pathlib import Path

from etflab.ledger import Ledger
from etflab.service import apply_commands, enqueue, scheduler_lock


class ServiceTest(unittest.TestCase):
    def test_web_queue_is_applied_in_order_and_terminal_stop_holds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "ledger.db")
            ledger.initialize()
            for action in ("create", "pause", "resume", "stop", "resume"):
                enqueue(ledger, "demo", action, {"strategy": "trend", "cash": 1000000})
            self.assertEqual(ledger.rows("SELECT * FROM account"), [])
            self.assertEqual(apply_commands(ledger), 5)
            self.assertEqual(ledger.rows("SELECT cash,state FROM account"), [{"cash": 1000000, "state": "stopped"}])
            self.assertEqual(apply_commands(ledger), 0)
            with scheduler_lock(root):
                with self.assertRaisesRegex(RuntimeError, "调度进程已运行"):
                    with scheduler_lock(root):
                        self.fail("锁应拒绝重复进程")

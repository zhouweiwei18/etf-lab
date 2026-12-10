import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from etflab.domain import SHANGHAI
from etflab.ledger import Ledger
from etflab.reports import operations_report
from etflab.service import scheduler_tick


class OperationsTest(unittest.TestCase):
    def test_restart_records_gap_and_restored_database_stays_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            ledger.create_account("a", 1_000_000)
            start = datetime(2026, 12, 10, 10, 0, tzinfo=SHANGHAI)
            scheduler_tick(ledger, start)
            scheduler_tick(Ledger(ledger.path), start + timedelta(seconds=16))
            gaps = ledger.rows("SELECT result FROM operation WHERE kind='gap'")
            self.assertEqual(gaps, [{"result": start.isoformat()}])
            dest = root / "restored.db"
            ledger.backup(dest)
            restored = Ledger(dest)
            self.assertEqual(restored.rows("SELECT cash FROM account"), [{"cash": 1_000_000}])
            restored.create_account("b", 500_000)
            with self.assertRaises(FileExistsError):
                ledger.backup(dest)
            self.assertEqual(restored.rows("SELECT COUNT(*) AS n FROM account"), [{"n": 2}])
            empty = root / "must-not-exist.db"
            with self.assertRaises(sqlite3.Error):
                Ledger(root / "missing.db").backup(empty)
            self.assertFalse(empty.exists())

    def test_report_excludes_provisional_valuation(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "online.db")
            ledger.initialize()
            ledger.create_account("a", 1_000_000)
            first = date(2026, 12, 10)
            last = first + timedelta(days=1)
            ledger.mark("a", first, {}, "known", True)
            ledger.mark("a", last, {"SH.510300": Decimal("10")}, "missing", False)
            report = operations_report(ledger, [first, last])[0]
            self.assertEqual(report["missing_days"], [str(last)])
            self.assertIsNone(report["pnl_cents"])

    def test_after_hours_backup_is_saved_only_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            ledger.create_account("first", 1_000_000)
            now = datetime(2026, 12, 10, 18, 0, tzinfo=SHANGHAI)
            scheduler_tick(ledger, now)
            ledger.create_account("later", 1_000_000)
            scheduler_tick(ledger, now + timedelta(seconds=10))
            backup = Ledger(root / "backups" / "online-2026-12-10.db")
            self.assertEqual(backup.rows("SELECT id FROM account"), [{"id": "first"}])
            self.assertEqual(len(ledger.rows("SELECT * FROM operation WHERE kind='backup'")), 1)

    def test_daily_backup_retries_after_transient_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            ledger.create_account("acct", 1_000_000)
            now = datetime(2026, 12, 10, 18, 5, tzinfo=SHANGHAI)
            # 用普通文件暂时占住 backups 目录导致第一次备份失败
            blocker = root / "backups"
            blocker.write_text("occupied")
            scheduler_tick(ledger, now)
            first_op = ledger.rows("SELECT result FROM operation WHERE kind='backup' AND day='2026-12-10'")[0]["result"]
            self.assertIn("备份失败", first_op)
            # 移除占位文件后重试，必须成功生成备份并更新状态
            blocker.unlink()
            scheduler_tick(ledger, now + timedelta(seconds=10))
            second_op = ledger.rows("SELECT result FROM operation WHERE kind='backup' AND day='2026-12-10'")[0]["result"]
            self.assertIn("备份校验完成", second_op)
            backup = Ledger(root / "backups" / "online-2026-12-10.db")
            self.assertEqual(backup.rows("SELECT id FROM account"), [{"id": "acct"}])

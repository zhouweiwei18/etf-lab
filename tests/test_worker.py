import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from etflab.ledger import Ledger
from etflab.worker import ResearchWorker, sandbox_command, submit_study


@unittest.skipUnless(os.getenv("ETFLAB_TEST_MAC_ISOLATION") == "1", "macOS 进程隔离需在允许 sandbox-exec 的环境验证")
class IsolationTest(unittest.TestCase):
    def test_restarted_scheduler_keeps_slot_until_child_exits(self):
        with tempfile.TemporaryDirectory(prefix="etflab-restart-") as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            submit_study(ledger, "first.json", "daily", "monthly", "2026-05-06", "2026-05-07", 10_000_000, 5)
            submit_study(ledger, "next.json", "daily", "monthly", "2026-05-06", "2026-05-07", 10_000_000, 5)
            with ledger.transaction() as db:
                db.execute("UPDATE study_job SET state='running' WHERE id=1")
            output = root / "studies" / "1"
            output.mkdir(parents=True)
            old_worker = ResearchWorker(root, ledger)
            lock = old_worker._take_slot()
            with lock:
                command = sandbox_command(Path.cwd(), root, output, [
                    sys.executable, "-B", "-c", "import sys; sys.stdin.read()",
                ])
                child = subprocess.Popen(command, stdin=subprocess.PIPE, pass_fds=(lock.fileno(),))
            try:
                worker = ResearchWorker(root, ledger)
                worker.recover()
                worker.tick()
                self.assertEqual(ledger.rows("SELECT state FROM study_job ORDER BY id"),
                                 [{"state": "running"}, {"state": "queued"}])
            finally:
                child.stdin.close()
                child.wait(timeout=5)
            self.assertEqual(child.returncode, 0)
            worker.recover()
            self.assertEqual(ledger.rows("SELECT state FROM study_job ORDER BY id"),
                             [{"state": "failed"}, {"state": "queued"}])

    def test_isolation_and_research_result(self):
        with tempfile.TemporaryDirectory(prefix="etflab-isolation-") as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            output = root / "test-output"
            output.mkdir()
            (output / "snapshot.json").write_text("{}")
            probe = """import pathlib, sys
root, output = map(pathlib.Path, sys.argv[1:])
for file, operation in [(root/'online.db', lambda p: p.read_bytes()),
                        (root/'online.db', lambda p: p.write_text('test')),
                        (root/'unexpected', lambda p: p.write_text('test')),
                        (output/'snapshot.json', lambda p: p.write_text('test'))]:
    try:
        operation(file)
    except PermissionError:
        pass
    else:
        raise AssertionError(f'意外允许: {file}')
(output/'allowed').write_text('test')
"""
            subprocess.run(sandbox_command(Path.cwd(), root, output, [
                sys.executable, "-B", "-c", probe, str(root), str(output)
            ]), check=True)
            snapshot = root / "snapshots"
            snapshot.mkdir()
            symbol = "SH.510300"
            rows = []
            for day in ("2026-04-30", "2026-05-06", "2026-05-07"):
                rows.append({"day": day, "verified": True, "market": {symbol: {
                    "open": "10", "reference": "10", "lower": "9", "upper": "11", "close": "10",
                    "adjusted": "10", "verified": True, "open_verified": True, "tradable": True,
                    "available": day + "T16:00:00+08:00",
                }}})
            (snapshot / "sample.json").write_text(json.dumps({
                "sessions": rows, "unsupported_actions": [], "listed": {symbol: "2012-05-28"},
                "rules": {symbol: [{"version": "fixture", "start": "2026-01-01", "end": "2026-12-31",
                                    "source": "测试", "same_day_sell": False, "lot": 100, "tick": "0.001",
                                    "fee_bps": 3, "min_fee": 500}]},
            }))
            submit_study(ledger, "sample.json", "daily", "monthly", "2026-05-06", "2026-05-07", 10_000_000, 5)
            worker = ResearchWorker(root, ledger)
            self.addCleanup(worker.stop)
            worker.tick()
            if worker.process is not None:
                worker.process.wait(timeout=5)
                worker.stop()
            job = ledger.rows("SELECT state,result FROM study_job")[0]
            report = root / "studies/1/error.log"
            self.assertEqual(job["state"], "done", report.read_text() if report.exists() else job)
            self.assertEqual(json.loads(job["result"])["strategy"]["fees_cents"], 500)

            # #18: 若快照文件在提交后被篡改（哈希不一致），worker 应拒绝执行并标记 failed
            import hashlib
            orig_bytes = (snapshot / "sample.json").read_bytes()
            orig_hash = hashlib.sha256(orig_bytes).hexdigest()
            job2_id = submit_study(
                ledger, "sample.json", "daily", "monthly", "2026-05-06", "2026-05-07",
                10_000_000, 5, snapshot_sha256=orig_hash,
            )
            (snapshot / "sample.json").write_text("{}")
            worker.tick()
            job2 = ledger.rows("SELECT state,result FROM study_job WHERE id=?", (job2_id,))[0]
            self.assertEqual(job2["state"], "failed")
            self.assertIn("哈希", job2["result"])

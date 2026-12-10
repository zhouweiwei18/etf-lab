"""回测任务使用 Apple Silicon 本机的进程隔离。无法建立隔离时保留失败状态。"""
import fcntl
import hashlib
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

from .strategies import VERSIONS

SNAPSHOT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.json")


def submit_study(
    ledger,
    snapshot,
    mode,
    strategy,
    first,
    last,
    capital,
    slippage,
    *,
    snapshot_sha256=None,
    client_request_id=None,
    request_fingerprint=None,
):
    if (not SNAPSHOT_NAME.fullmatch(snapshot) or mode not in ("daily", "replay")
            or strategy not in VERSIONS or date.fromisoformat(first) > date.fromisoformat(last)
            or not 0 < capital <= 100_000_000_000 or not 0 <= slippage <= 100):
        raise ValueError("回测输入无效")
    with ledger.transaction() as db:
        return db.execute("""
            INSERT INTO study_job(snapshot,mode,strategy,first,last,capital,slippage,
                                  snapshot_sha256,client_request_id,request_fingerprint)
            VALUES(?,?,?,?,?,?,?,?,?,?)
        """, (snapshot, mode, strategy, first, last, capital, slippage,
              snapshot_sha256, client_request_id, request_fingerprint)).lastrowid


def sandbox_command(main_directory, root, output, arguments):
    # 外层进程拥有在线文件权限，子进程只可写本次研究的结果目录。
    root = root.resolve()
    output = output.resolve()
    allowed_entry = Path(main_directory).resolve()
    profile = f"""(version 1)
    (allow default)
    (deny network*)
    (deny file-write*)
    (allow file-write* (subpath {json.dumps(str(output))}) (literal "/dev/null"))
    (deny file-write* (literal {json.dumps(str(output / "snapshot.json"))})
                     (literal {json.dumps(str(output / "snapshot.sha256"))}))
    (deny file-read-data (require-all (subpath {json.dumps(str(root))})
                                    (require-not (subpath {json.dumps(str(output))}))))
    """
    # online.db 及 WAL 必须保持在 root 下，研究的当前目录与 root 分开。
    if allowed_entry == root or allowed_entry.is_relative_to(root) or root.is_relative_to(output):
        raise ValueError("回测隔离路径配置错误")
    return ["/usr/bin/sandbox-exec", "-p", profile, *arguments]


class ResearchWorker:
    def __init__(self, root, ledger):
        self.root = root.resolve()
        self.ledger = ledger
        self.process = None
        self.job = None

    def recover(self):
        slot = self._take_slot()
        if slot is not None:
            with slot, self.ledger.transaction() as db:
                self._record_interrupted(db)

    def _take_slot(self):
        lock = (self.root / "research.lock").open("a+")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            return None
        except OSError:
            lock.close()
            raise
        return lock

    @staticmethod
    def _record_interrupted(db):
        db.execute("UPDATE study_job SET state='failed',result=? WHERE state='running'",
                   ("调度进程中断，所有实验输出保留以便核查",))

    def tick(self):
        if self.process is not None:
            code = self.process.poll()
            if code is None:
                return
            self._finish(code)
        slot = self._take_slot()
        if slot is None:
            return
        with slot:
            with self.ledger.transaction() as db:
                self._record_interrupted(db)
                job = db.execute("SELECT * FROM study_job WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
                if not job:
                    return
                db.execute("UPDATE study_job SET state='running' WHERE id=?", (job["id"],))
            self.job = job
            try:
                self._start(slot.fileno())
            except (ValueError, OSError, RuntimeError) as exc:
                self._write_result("failed", str(exc))

    def _start(self, slot_fd):
        job = self.job
        incoming = self.root / "snapshots" / job["snapshot"]
        if not incoming.is_file() or incoming.is_symlink() or incoming.stat().st_size > 120_000_000:
            raise ValueError("快照不存在、不是常规本地文件或超出大小限制")
        output = self.root / "studies" / str(job["id"])
        output.mkdir(parents=True, exist_ok=False)
        data = incoming.read_bytes()
        frozen_hash = hashlib.sha256(data).hexdigest()
        expected_hash = job["snapshot_sha256"] if "snapshot_sha256" in job.keys() else None
        if expected_hash and frozen_hash != expected_hash:
            raise ValueError("快照文件内容哈希与提交时不一致，已中止回测")
        frozen = output / "snapshot.json"
        frozen.write_bytes(data)
        frozen.chmod(0o400)
        (output / "snapshot.sha256").write_text(frozen_hash)
        entry = Path(__file__).resolve().parent.parent
        arguments = [sys.executable, "-B", "-m", "etflab", job["mode"],
                     str(frozen), str(output / "book.db"), job["strategy"], job["first"], job["last"],
                     "--initial-cents", str(job["capital"]), "--slippage-bps", str(job["slippage"])]
        command = sandbox_command(entry, self.root, output, arguments)
        with (output / "result.json").open("wb") as report, (output / "error.log").open("wb") as error:
            self.process = subprocess.Popen(command, cwd=entry, stdout=report, stderr=error, pass_fds=(slot_fd,),
                                            env={"PATH": "/usr/bin:/bin", "PYTHONNOUSERSITE": "1"})

    def _finish(self, code):
        job = self.job
        if code != 0:
            self._write_result("failed", f"研究子进程退出码 {code}，详情见实验目录 error.log")
            return
        report = self.root / "studies" / str(job["id"]) / "result.json"
        try:
            result = json.loads(report.read_text())
        except (ValueError, OSError):
            self._write_result("failed", "研究进程未返回可读取的 JSON 报告")
            return
        self._write_result("done", json.dumps(result, ensure_ascii=False))

    def _write_result(self, state, result):
        with self.ledger.transaction() as db:
            db.execute("UPDATE study_job SET state=?,result=? WHERE id=?",
                       (state, result, self.job["id"]))
        self.process = None
        self.job = None

    def stop(self):
        if self.process is None:
            return
        code = self.process.poll()
        if code is not None:
            self._finish(code)
            return
        self.process.terminate()
        try:
            code = self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            code = self.process.wait()
        if code == 0:
            self._finish(code)
        else:
            self._write_result("failed", "调度停止，研究子进程已中断")

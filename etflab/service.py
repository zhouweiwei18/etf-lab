import fcntl
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

from .domain import BAR_DEADLINE, SHANGHAI, trade_windows
from .ledger import OPEN, Ledger
from .online import process_day
from .strategies import VERSIONS

TRANSITIONS = {"active": {"pause": "paused", "stop": "stopped"},
               "paused": {"resume": "active", "stop": "stopped"}}


def enqueue(ledger, account, action, payload=None):
    if action not in ("create", "pause", "resume", "stop", "cancel"):
        raise ValueError("不支持的账户操作")
    with ledger.transaction() as db:
        return db.execute("INSERT INTO command(account,action,payload) VALUES(?,?,?)",
                          (account, action, json.dumps(payload or {}))).lastrowid


def _apply_command(db, ledger, request):
    account = request["account"]
    action = request["action"]
    row = db.execute("SELECT state FROM account WHERE id=?", (account,)).fetchone()
    payload = json.loads(request["payload"])
    if action == "create":
        if row:
            return "账户已存在"
        if account.startswith(("acceptance-", "benchmark:")):
            return "账户名称属于系统保留命名范围"
        strategy, cash = payload.get("strategy"), payload.get("cash")
        if strategy not in VERSIONS or type(cash) is not int or not 0 < cash <= 100_000_000_000:
            return "账户参数无效"
        db.execute("INSERT INTO account(id,initial_cash,cash,strategy) VALUES(?,?,?,?)",
                   (account, cash, cash, strategy))
        db.execute("INSERT INTO cashflow VALUES(?,?,?)", (account, "initial", cash))
        return "完成"
    if not row:
        return "账户不存在"
    if action == "cancel":
        order = db.execute(f"SELECT id FROM orders WHERE account=? AND id=? AND state IN {OPEN}",
                           (account, payload.get("order"))).fetchone()
        if not order:
            return "委托不存在或状态不可撤销"
        ledger._close(db, order["id"], "cancelled", "主动撤单")
        return "完成"
    target = TRANSITIONS.get(row["state"], {}).get(action)
    if target is None:
        return "该账户当前状态不可执行此操作"
    if action in ("pause", "stop"):
        for order in db.execute(f"SELECT id FROM orders WHERE account=? AND state IN {OPEN}", (account,)):
            ledger._close(db, order["id"], "cancelled", "策略暂停或停止")
    db.execute("UPDATE account SET state=? WHERE id=?", (target, account))
    return "完成"


def apply_commands(ledger):
    processed = 0
    while True:
        with ledger.transaction() as db:
            request = db.execute("SELECT * FROM command WHERE result IS NULL ORDER BY id LIMIT 1").fetchone()
            if not request:
                return processed
            result = _apply_command(db, ledger, request)
            db.execute("UPDATE command SET result=? WHERE id=?", (result, request["id"]))
        processed += 1


@contextmanager
def scheduler_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "scheduler.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("调度进程已运行") from exc
        yield


def scheduler_tick(ledger: Ledger, now: datetime, clock=None):
    moment = now.astimezone(SHANGHAI)
    apply_commands(ledger)
    ledger.expire(moment)
    process_day(ledger.path.parent, ledger, moment, clock)
    with ledger.transaction() as db:
        prior = db.execute("""
            SELECT result FROM operation WHERE kind='heartbeat' AND instance='scheduler'
                AND slot='latest' ORDER BY day DESC LIMIT 1
        """).fetchone()
        if prior:
            previous = datetime.fromisoformat(prior["result"])
            if moment - previous > timedelta(seconds=15) or previous > moment:
                db.execute("INSERT OR IGNORE INTO operation VALUES('gap','scheduler',?,?,?)",
                           (moment.date().isoformat(), moment.isoformat(), previous.isoformat()))
        db.execute("""
            INSERT OR REPLACE INTO operation VALUES('heartbeat','scheduler',?,?,?)
        """, (moment.date().isoformat(), "latest", moment.isoformat()))
        for side, start, end in trade_windows(moment.date()):
            if start <= moment <= end + BAR_DEADLINE:
                db.execute("INSERT OR IGNORE INTO operation VALUES('heartbeat','scheduler',?,?,?)",
                           (moment.date().isoformat(), side, moment.isoformat()))
    if moment.hour >= 18:
        _daily_backup(ledger, moment.date())


def _daily_backup(ledger, day):
    existing = ledger.rows(
        "SELECT result FROM operation WHERE kind='backup' AND instance='scheduler' AND day=? AND slot='daily'",
        (str(day),),
    )
    if existing and existing[0]["result"].startswith("备份校验完成"):
        return
    destination = ledger.path.parent / "backups" / f"online-{day}.db"
    try:
        destination.parent.mkdir(exist_ok=True)
        if destination.is_file():
            try:
                existing_check = Ledger(destination)
                if (existing_check.rows("PRAGMA integrity_check") != [{"integrity_check": "ok"}]
                        or existing_check.rows("PRAGMA foreign_key_check")):
                    destination.unlink(missing_ok=True)
            except (OSError, sqlite3.Error):
                destination.unlink(missing_ok=True)
        if not destination.is_file():
            ledger.backup(destination)
        check = Ledger(destination)
        if (check.rows("PRAGMA integrity_check") != [{"integrity_check": "ok"}]
                or check.rows("PRAGMA foreign_key_check")):
            raise RuntimeError("备份文件无法通过数据库校验")
        status = f"备份校验完成 · {destination.name}"
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        status = f"备份失败 · {type(exc).__name__}"
    with ledger.transaction() as db:
        db.execute("""
            INSERT INTO operation VALUES('backup','scheduler',?,'daily',?)
            ON CONFLICT(kind,instance,day,slot) DO UPDATE SET result=excluded.result
        """, (str(day), status))

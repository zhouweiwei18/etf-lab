import argparse
import json
import signal
from datetime import date, datetime
from pathlib import Path
from threading import Event

from .domain import SHANGHAI
from .ledger import Ledger
from .online import arm_trial
from .service import scheduler_lock, scheduler_tick
from .strategies import VERSIONS
from .study import run_study
from .worker import ResearchWorker


def _snapshot_event_state(ledger):
    if not ledger.path.is_file():
        return {}, {}, 0, None
    commands = {row["id"]: row["result"] for row in ledger.rows("SELECT id,result FROM command")}
    studies = {row["id"]: row["state"] for row in ledger.rows("SELECT id,state FROM study_job")}
    issues = ledger.rows("SELECT COALESCE(MAX(id),0) AS max_id FROM reconcile_issue")[0]["max_id"]
    fills_row = ledger.rows("SELECT COUNT(*) AS n, COALESCE(MAX(processed),'') AS last FROM fill")[0]
    orders_row = ledger.rows(
        "SELECT COUNT(*) AS n, "
        "COALESCE(SUM(CASE WHEN state='expired' THEN 1 ELSE 0 END),0) AS exp, "
        "COALESCE(SUM(CASE WHEN state='filled' THEN 1 ELSE 0 END),0) AS fil, "
        "COALESCE(SUM(CASE WHEN state='partial' THEN 1 ELSE 0 END),0) AS par, "
        "COALESCE(SUM(CASE WHEN state='rejected' THEN 1 ELSE 0 END),0) AS rej, "
        "COALESCE(SUM(CASE WHEN state='cancelled' THEN 1 ELSE 0 END),0) AS can "
        "FROM orders"
    )[0]
    marks_row = ledger.rows(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cash+holdings+receivable),0) AS total, "
        "COALESCE(SUM(final),0) AS finals FROM mark"
    )[0]
    cash_row = ledger.rows("SELECT COALESCE(SUM(cash),0) AS total FROM account")[0]
    trading_sig = (
        (fills_row["n"], fills_row["last"]),
        (orders_row["n"], orders_row["exp"], orders_row["fil"], orders_row["par"], orders_row["rej"], orders_row["can"]),
        (marks_row["n"], marks_row["total"], marks_row["finals"]),
        cash_row["total"],
    )
    return commands, studies, issues, trading_sig


def _emit_state_changes(ledger, previous_state, on_event):
    prev_cmds, prev_studies, prev_issue_id, prev_trading = previous_state
    curr_cmds, curr_studies, curr_issue_id, curr_trading = _snapshot_event_state(ledger)
    cmd_changed = [
        {"id": cid, "result": res}
        for cid, res in curr_cmds.items()
        if res is not None and prev_cmds.get(cid) != res
    ]
    if cmd_changed:
        on_event("command_updated", {"commands": cmd_changed})
    if cmd_changed or (curr_trading is not None and prev_trading != curr_trading):
        on_event("accounts_updated", {"reason": "command_applied" if cmd_changed else "ledger_updated"})
    study_changed = [
        {"id": sid, "state": state}
        for sid, state in curr_studies.items()
        if prev_studies.get(sid) != state
    ]
    if study_changed:
        on_event("study_updated", {"studies": study_changed})
    if curr_issue_id > prev_issue_id:
        on_event("reconcile_issue", {"latest_id": curr_issue_id})
    return curr_cmds, curr_studies, curr_issue_id, curr_trading


def run_scheduler(root, once=False, ready=None, *, stopped=None, wakeup=None, on_event=None):
    ledger = Ledger(root / "online.db")

    def local_now():
        return datetime.now(SHANGHAI)

    with scheduler_lock(root):
        ledger.initialize()
        if once:
            scheduler_tick(ledger, local_now(), local_now)
            return
        worker = ResearchWorker(root, ledger)
        worker.recover()
        manage_signals = stopped is None
        if stopped is None:
            stopped = Event()
            signal.signal(signal.SIGTERM, lambda *_: stopped.set())
        state_cache = _snapshot_event_state(ledger) if on_event else None
        try:
            scheduler_tick(ledger, local_now(), local_now)
            worker.tick()
            if on_event:
                state_cache = _emit_state_changes(ledger, state_cache, on_event)
                on_event("heartbeat", {"at": local_now().isoformat(timespec="seconds")})
            if ready:
                ready()
            last_heartbeat = local_now()
            while not stopped.is_set():
                if wakeup is not None:
                    triggered = wakeup.wait(timeout=1.0)
                    if triggered:
                        wakeup.clear()
                else:
                    stopped.wait(1.0)
                if stopped.is_set():
                    break
                scheduler_tick(ledger, local_now(), local_now)
                worker.tick()
                if on_event:
                    state_cache = _emit_state_changes(ledger, state_cache, on_event)
                    now = local_now()
                    if (now - last_heartbeat).total_seconds() >= 5:
                        last_heartbeat = now
                        on_event("heartbeat", {"at": now.isoformat(timespec="seconds")})
        finally:
            if manage_signals:
                signal.signal(signal.SIGTERM, signal.SIG_DFL)
            worker.stop()
            if on_event and state_cache is not None:
                _emit_state_changes(ledger, state_cache, on_event)


def main():
    parser = argparse.ArgumentParser(description="个人 ETF 量化实验室")
    actions = parser.add_subparsers(dest="action", required=True)
    for name, description in (("daily", "运行冻结快照的日线近似研究"), ("replay", "逐根回放冻结的分钟快照")):
        command = actions.add_parser(name, help=description)
        command.add_argument("snapshot", type=Path)
        command.add_argument("ledger", type=Path)
        command.add_argument("strategy", choices=VERSIONS)
        command.add_argument("first", type=date.fromisoformat)
        command.add_argument("last", type=date.fromisoformat)
        command.add_argument("--initial-cents", type=int, default=10_000_000)
        command.add_argument("--slippage-bps", type=int, default=5)
    schedule = actions.add_parser("schedule", help="启动调度进程")
    schedule.add_argument("--root", type=Path, default=Path("data"))
    schedule.add_argument("--once", action="store_true")
    backup = actions.add_parser("backup", help="生成在线账本一致性备份")
    backup.add_argument("source", type=Path)
    backup.add_argument("destination", type=Path)
    trial = actions.add_parser("arm-trial", help="登记单个交易日的本地小额模拟验收账户")
    trial.add_argument("execution_day", type=date.fromisoformat)
    trial.add_argument("--root", type=Path, default=Path("data"))
    args = parser.parse_args()
    if args.action == "arm-trial":
        ledger = Ledger(args.root / "online.db")
        if not ledger.path.is_file():
            trial.error("请先通过调度初始化在线账本")
        try:
            print(arm_trial(args.root, ledger, args.execution_day, datetime.now(SHANGHAI)))
        except (KeyError, OSError, TypeError, ValueError) as exc:
            trial.error(str(exc))
        return
    if args.action == "schedule":
        run_scheduler(args.root, args.once)
        return
    if args.action == "backup":
        Ledger(args.source).backup(args.destination)
        return
    result = run_study(args.snapshot, args.ledger, args.strategy, args.first, args.last,
                       args.initial_cents, args.slippage_bps, minute=args.action == "replay")
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()

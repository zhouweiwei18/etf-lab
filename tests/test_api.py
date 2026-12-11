import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request as URLRequest, urlopen

from etflab.api import create_api_app
from etflab.domain import SHANGHAI, Bar, Rule
from etflab.events import EventBus
from etflab.ledger import Ledger
from etflab.performance import performance
from etflab.service import apply_commands


async def api_request(app, path, method="GET", body=None, token="test-secret-token-123456", extra_headers=None):
    headers = [(b"host", b"127.0.0.1:9000")]
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    if extra_headers:
        for k, v in extra_headers.items():
            headers.append((k.lower().encode(), v.encode()))
    raw_body = b""
    if isinstance(body, (dict, list)):
        raw_body = json.dumps(body).encode("utf-8")
        headers.append((b"content-type", b"application/json"))
    elif isinstance(body, bytes):
        raw_body = body
    sent = []
    messages = [{"type": "http.request", "body": raw_body, "more_body": False}]

    async def receive():
        return messages.pop(0)

    async def send(message):
        sent.append(message)

    address = urlsplit(path)
    await app({
        "type": "http",
        "http_version": "1.1",
        "asgi": {"version": "3.0"},
        "method": method,
        "scheme": "http",
        "path": address.path,
        "raw_path": address.path.encode(),
        "query_string": address.query.encode(),
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 10000),
        "server": ("127.0.0.1", 9000),
    }, receive, send)
    payload_bytes = b"".join(message.get("body", b"") for message in sent[1:])
    text = payload_bytes.decode("utf-8")
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = text
    return sent[0]["status"], parsed


def sample_snapshot_payload(with_minutes=False, unsupported=None):
    rows = []
    for day in ("2026-04-30", "2026-05-06", "2026-05-07"):
        entry = {
            "open": "10",
            "reference": "10",
            "lower": "9",
            "upper": "11",
            "close": "10",
            "adjusted": "10",
            "verified": True,
            "open_verified": True,
            "tradable": True,
            "available": day + "T16:00:00+08:00",
        }
        if with_minutes:
            entry["reference_verified"] = True
            entry["minutes"] = [{
                "end": day + "T10:05:00+08:00",
                "available": day + "T10:05:05+08:00",
                "low": "9.9",
                "high": "10.1",
                "close": "10",
                "volume": 1000,
                "status_known": True,
                "complete": True,
                "halted": False,
                "revision": "rev1",
            }]
        rows.append({"day": day, "verified": True, "market": {"SH.510300": entry}})
    return {
        "sessions": rows,
        "unsupported_actions": unsupported or [],
        "listed": {"SH.510300": "2012-05-28"},
        "rules": {
            "SH.510300": [{
                "version": "fixture",
                "start": "2026-01-01",
                "end": "2026-12-31",
                "source": "测试",
                "same_day_sell": False,
                "lot": 100,
                "tick": "0.001",
                "fee_bps": 3,
                "min_fee": 500,
            }]
        },
    }


class APITests(unittest.TestCase):
    def test_auth_health_and_snapshots_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            bus = EventBus()
            app = create_api_app(root, token="test-secret-token-123456", bus=bus)

            status, _ = asyncio.run(api_request(app, "/api/v1/health", token=None))
            self.assertEqual(status, 401)
            status, _ = asyncio.run(api_request(app, "/api/v1/health", token="wrong"))
            self.assertEqual(status, 401)

            status, health = asyncio.run(api_request(app, "/api/v1/health"))
            self.assertEqual(status, 200)
            self.assertEqual(health["status"], "running")
            self.assertEqual(health["admission_status"], "unconfigured")

            # 导入合法快照两次，验证自动重命名不覆盖
            raw = json.dumps(sample_snapshot_payload()).encode("utf-8")
            status, first = asyncio.run(api_request(
                app, "/api/v1/snapshots/import", "POST", raw,
                extra_headers={"X-Filename": "my-sample.json"},
            ))
            self.assertEqual(status, 200)
            self.assertEqual(first["snapshot"]["filename"], "my-sample.json")
            self.assertTrue(first["snapshot"]["valid"])
            self.assertFalse(first["snapshot"]["has_minutes"])

            status, second = asyncio.run(api_request(
                app, "/api/v1/snapshots/import", "POST", raw,
                extra_headers={"X-Filename": "my-sample.json"},
            ))
            self.assertEqual(status, 200)
            self.assertEqual(second["snapshot"]["filename"], "my-sample-2.json")

            # 导入损坏 JSON 应返回 422 且不落地
            status, err = asyncio.run(api_request(
                app, "/api/v1/snapshots/import", "POST", b"{bad json",
                extra_headers={"X-Filename": "bad.json"},
            ))
            self.assertEqual(status, 422)
            self.assertIn("file", err["field_errors"])
            self.assertFalse((root / "snapshots" / "bad.json").exists())

            status, listing = asyncio.run(api_request(app, "/api/v1/snapshots"))
            self.assertEqual(status, 200)
            self.assertEqual(len(listing["snapshots"]), 2)

            status, deleted = asyncio.run(api_request(app, "/api/v1/snapshots/my-sample-2.json", "DELETE"))
            self.assertEqual(status, 200)
            self.assertEqual(deleted["deleted"], "my-sample-2.json")

    def test_queued_snapshot_delete_guard_and_retry_after_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            app = create_api_app(root, token="test-secret-token-123456", bus=EventBus())
            raw = json.dumps(sample_snapshot_payload()).encode("utf-8")
            asyncio.run(api_request(app, "/api/v1/snapshots/import", "POST", raw,
                                    extra_headers={"X-Filename": "guard.json"}))
            body = {"snapshot": "guard.json", "mode": "daily", "strategy": "monthly",
                    "first": "2026-05-06", "last": "2026-05-07", "capital_cents": 10_000_000,
                    "slippage_bps": 5, "client_request_id": "guard-req-1"}
            status, job = asyncio.run(api_request(app, "/api/v1/studies", "POST", body))
            self.assertEqual(status, 200)

            # 排队中的任务引用该快照时拒绝删除
            status, _ = asyncio.run(api_request(app, "/api/v1/snapshots/guard.json", "DELETE"))
            self.assertEqual(status, 409)
            self.assertTrue((root / "snapshots" / "guard.json").exists())

            # 任务结束后可删除，且相同请求重试仍判定为重复而非参数冲突
            with ledger.transaction() as db:
                db.execute("UPDATE study_job SET state='done' WHERE id=?", (job["job_id"],))
            status, _ = asyncio.run(api_request(app, "/api/v1/snapshots/guard.json", "DELETE"))
            self.assertEqual(status, 200)
            status, again = asyncio.run(api_request(app, "/api/v1/studies", "POST", body))
            self.assertEqual(status, 200)
            self.assertTrue(again["deduplicated"])
            status, conflict = asyncio.run(api_request(app, "/api/v1/studies", "POST", {**body, "strategy": "trend"}))
            self.assertEqual(status, 422)

    def test_health_uses_latest_day_heartbeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            now = datetime.now(SHANGHAI)
            with ledger.transaction() as db:
                for day, stamp in (("2000-01-01", "2000-01-01T23:59:59+08:00"),
                                   (now.date().isoformat(), now.isoformat())):
                    db.execute("INSERT INTO operation(kind,instance,day,slot,result) VALUES('heartbeat','scheduler',?,'latest',?)",
                               (day, stamp))
            app = create_api_app(root, token="test-secret-token-123456", bus=EventBus())
            status, health = asyncio.run(api_request(app, "/api/v1/health"))
            self.assertEqual(status, 200)
            self.assertLess(json.dumps(health).count("2000"), 1)

    def test_study_validation_idempotency_report_and_compare(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            bus = EventBus()
            app = create_api_app(root, token="test-secret-token-123456", bus=bus)

            raw = json.dumps(sample_snapshot_payload(with_minutes=False, unsupported=["2026-05-08"])).encode("utf-8")
            asyncio.run(api_request(app, "/api/v1/snapshots/import", "POST", raw,
                                    extra_headers={"X-Filename": "daily.json"}))

            # 字段级校验：日期越界 + replay 模式无分钟数据 + 滑点超限
            status, err = asyncio.run(api_request(app, "/api/v1/studies", "POST", {
                "snapshot": "daily.json",
                "mode": "replay",
                "strategy": "monthly",
                "first": "2026-05-01",
                "last": "2026-05-07",
                "capital_cents": 10_000_000,
                "slippage_bps": 200,
            }))
            self.assertEqual(status, 422)
            self.assertIn("mode", err["field_errors"])
            self.assertIn("first", err["field_errors"])
            self.assertIn("slippage_bps", err["field_errors"])

            # 幂等提交与事件唤醒
            req_payload = {
                "snapshot": "daily.json",
                "mode": "daily",
                "strategy": "monthly",
                "first": "2026-05-06",
                "last": "2026-05-07",
                "capital_cents": 10_000_000,
                "slippage_bps": 5,
                "client_request_id": "req-abc-123",
            }
            status, created = asyncio.run(api_request(app, "/api/v1/studies", "POST", req_payload))
            self.assertEqual(status, 200)
            self.assertTrue(bus.wakeup.is_set())
            self.assertFalse(created["deduplicated"])

            status, dup = asyncio.run(api_request(app, "/api/v1/studies", "POST", req_payload))
            self.assertEqual(status, 200)
            self.assertTrue(dup["deduplicated"])
            self.assertEqual(dup["job_id"], created["job_id"])

            # 注入两项已完成报告数据并验证详情、胜率/盈亏比/超额、缺失估值拦截
            start, end = "2026-05-06", "2026-05-07"
            marks_done = [dict(day=d, cash=10_000_000, holdings=0, receivable=0, final=1) for d in (start, end)]
            fills_done = [{"pnl": 1500, "qty": 100, "fee": 500, "gross": 100_000},
                          {"pnl": -500, "qty": 100, "fee": 500, "gross": 100_000}]
            s_metrics = performance(marks_done, [start, end], 10_000_000, fills_done, 200)
            b_metrics = performance(marks_done, [start, end], 10_000_000, [], 0)
            report = json.dumps({
                "strategy": s_metrics,
                "benchmark": b_metrics,
                "excess_return": 0.01,
                "snapshot": "sha-test",
                "mode": "日线近似，容量未建模",
                "version": "monthly-v1",
            })
            with ledger.transaction() as db:
                db.execute("UPDATE study_job SET state='done', result=? WHERE id=1", (report,))
                db.execute("""
                    INSERT INTO study_job(snapshot,mode,strategy,first,last,capital,slippage,state,result)
                    VALUES('daily.json','daily','trend',?,?,10000000,5,'done',?)
                """, (start, end, report))
                db.execute("""
                    INSERT INTO study_job(snapshot,mode,strategy,first,last,capital,slippage,state,result)
                    VALUES('daily.json','replay','monthly',?,?,10000000,5,'done',?)
                """, (start, end, report))

            book1 = root / "studies" / "1"
            book1.mkdir(parents=True)
            b1 = Ledger(book1 / "book.db")
            b1.initialize()
            b1.create_account("strategy", 10_000_000)
            b1.create_account("benchmark", 10_000_000)
            b1.mark("strategy", start, {}, "s1", True)
            b1.mark("strategy", end, {}, "s2", False)
            b1.mark("benchmark", start, {}, "s1", True)
            b1.mark("benchmark", end, {}, "s2", True)

            status, detail = asyncio.run(api_request(app, "/api/v1/studies/1"))
            self.assertEqual(status, 200)
            self.assertAlmostEqual(detail["summary"]["strategy"]["win_rate"], 0.5)
            self.assertAlmostEqual(detail["summary"]["strategy"]["profit_loss_ratio"], 3.0)
            self.assertEqual(detail["nav_series"][1]["strategy_nav_cents"], None)
            self.assertFalse(detail["nav_series"][1]["strategy_final"])
            self.assertEqual(detail["nav_series"][1]["benchmark_nav_cents"], 10_000_000)

            book2 = root / "studies" / "2"
            book2.mkdir(parents=True)
            b2 = Ledger(book2 / "book.db")
            b2.initialize()
            b2.create_account("strategy", 10_000_000)
            b2.mark("strategy", start, {}, "s1", True)
            b2.mark("strategy", end, {}, "s2", True)

            status, cmp_res = asyncio.run(api_request(app, "/api/v1/studies/compare", "POST", {"job_ids": [1, 2]}))
            self.assertEqual(status, 200)
            self.assertEqual(len(cmp_res["items"]), 2)

            status, mode_err = asyncio.run(api_request(app, "/api/v1/studies/compare", "POST", {"job_ids": [1, 3]}))
            self.assertEqual(status, 422)
            self.assertIn("相同行情模式", mode_err["message"])

            incomplete = performance(marks_done[:1], [start, end], 10_000_000, [], 0)
            bad_report = json.loads(report)
            bad_report["strategy"] = incomplete
            with ledger.transaction() as db:
                db.execute("UPDATE study_job SET result=? WHERE id=2", (json.dumps(bad_report),))
            status, cmp_err = asyncio.run(api_request(app, "/api/v1/studies/compare", "POST", {"job_ids": [1, 2]}))
            self.assertEqual(status, 422)
            self.assertIn("缺少起点或终点的最终估值", cmp_err["message"])

    def test_commands_paper_lineage_system_backup_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            bus = EventBus()
            app = create_api_app(root, token="test-secret-token-123456", bus=bus)

            # 创建账户 -> 执行 -> 暂停 -> 恢复 -> 停止 -> 再次恢复应被 422 拦截
            status, cmd = asyncio.run(api_request(app, "/api/v1/commands", "POST", {
                "action": "create",
                "account": "alpha",
                "strategy": "trend",
                "capital_cents": 10_000_000,
            }))
            self.assertEqual(status, 200)
            apply_commands(ledger)
            status, cmd_state = asyncio.run(api_request(app, f"/api/v1/commands/{cmd['command_id']}"))
            self.assertEqual(status, 200)
            self.assertEqual(cmd_state["status"], "done")

            # 创建测试委托并撮合部分成交
            with ledger.transaction() as db:
                db.execute(
                    "INSERT INTO signal VALUES('sig-1','alpha','2026-12-09','trend-v1',?)",
                    (json.dumps({"reason": "收盘高于 120 日均线", "weights": {"SH.510300": "0.8"}}),),
                )
            start = datetime(2026, 12, 10, 10, 0, tzinfo=SHANGHAI)
            end = start + timedelta(minutes=5)
            available = end + timedelta(seconds=5)
            rule = Rule("SH.510300", "r1", start.date(), start.date(), "合成", False)
            order_id = ledger.submit("alpha", "sig-1", "SH.510300", "buy", 200, Decimal("10.20"),
                                     start, start, end, rule)
            bar = Bar("SH.510300", start, end, available, Decimal("9.90"), Decimal("10.10"), Decimal("10.00"),
                      10000, "rev1", Decimal("9"), Decimal("11"), True)
            self.assertEqual(ledger.process_bar("alpha", bar, available, rule), 100)

            status, cancel_cmd = asyncio.run(api_request(app, "/api/v1/commands", "POST", {
                "action": "cancel",
                "account": "alpha",
                "order_id": order_id,
            }))
            self.assertEqual(status, 200)
            status, paper = asyncio.run(api_request(app, "/api/v1/accounts/alpha/paper"))
            self.assertEqual(status, 200)
            self.assertEqual(paper["orders"][0]["signal_reason"], "收盘高于 120 日均线")
            self.assertTrue(paper["orders"][0]["pending_cancel"])

            apply_commands(ledger)
            status, paper_after = asyncio.run(api_request(app, "/api/v1/accounts/alpha/paper"))
            self.assertEqual(paper_after["orders"][0]["state"], "cancelled")
            self.assertFalse(paper_after["orders"][0]["pending_cancel"])

            # 停止账户后禁止恢复
            asyncio.run(api_request(app, "/api/v1/commands", "POST", {"action": "stop", "account": "alpha"}))
            apply_commands(ledger)
            status, resume_err = asyncio.run(api_request(app, "/api/v1/commands", "POST", {
                "action": "resume",
                "account": "alpha",
            }))
            self.assertEqual(status, 422)
            self.assertIn("action", resume_err["field_errors"])

            # 手动备份与日志读取
            logs_dir = root / "Logs"
            logs_dir.mkdir()
            (logs_dir / "engine.log").write_text("line1\nline2\n", encoding="utf-8")
            status, backup_res = asyncio.run(api_request(app, "/api/v1/system/backup", "POST", {}))
            self.assertEqual(status, 200)
            self.assertTrue(backup_res["verified"])
            self.assertTrue(Path(backup_res["path"]).is_file())

            status, logs_res = asyncio.run(api_request(app, "/api/v1/system/logs?source=engine&tail=50"))
            self.assertEqual(status, 200)
            self.assertEqual(logs_res["lines"], ["line1", "line2"])

            status, sys_res = asyncio.run(api_request(app, "/api/v1/system"))
            self.assertEqual(status, 200)
            self.assertEqual(sys_res["market_admission"]["status"], "unconfigured")
            self.assertEqual(len(sys_res["backups"]), 1)

            # 篡改消费进度后触发对账冻结，系统接口应完整记录差额
            with ledger.transaction() as db:
                db.execute("UPDATE consumption SET used=99")
            self.assertFalse(ledger.reconcile("alpha"))
            status, sys_after_issue = asyncio.run(api_request(app, "/api/v1/system"))
            self.assertEqual(status, 200)
            self.assertEqual(len(sys_after_issue["reconcile_issues"]), 1)
            diff = sys_after_issue["reconcile_issues"][0]["differences"][0]
            self.assertEqual(diff["项目"], "Bar 消费进度")
            self.assertEqual(diff["账本"], 99)
            self.assertEqual(diff["应有"], 100)

    def test_desktop_engine_subprocess_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ready = root / "engine.ready"
            token = "subprocess-token-abcdef0123456789"
            env = {
                **os.environ,
                "ETFLAB_API_TOKEN": token,
                "PYTHONUNBUFFERED": "1",
            }
            proc = subprocess.Popen(
                [sys.executable, "-B", "-m", "etflab.desktop", "engine", str(root), str(ready)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            try:
                deadline = time.monotonic() + 10
                while not ready.is_file():
                    if proc.poll() is not None:
                        out, err = proc.communicate(timeout=2)
                        self.fail(f"engine exited early: {proc.returncode} {out!r} {err!r}")
                    if time.monotonic() > deadline:
                        self.fail("engine ready file timeout")
                    time.sleep(0.05)

                info = json.loads(ready.read_text())
                req = URLRequest(
                    f"http://127.0.0.1:{info['port']}/api/v1/health",
                    headers={"Authorization": f"Bearer {token}"},
                )
                with urlopen(req, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    data = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(data["status"], "running")
                    self.assertTrue(data["scheduler_alive"])
                    self.assertIsNone(data["scheduler_error"])
            finally:
                proc.terminate()
                proc.wait(timeout=8)
                if proc.stdin:
                    proc.stdin.close()
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
            self.assertIn(proc.returncode, (0, -15))

    def test_health_reports_degraded_when_scheduler_thread_dies_and_emits_fill_events(self):
        from threading import Thread
        from etflab.__main__ import _emit_state_changes, _snapshot_event_state
        from etflab.domain import Rule

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            ledger.create_account("acct", 1_000_000)

            # #11: 调度线程崩溃退出后，/api/v1/health 必须报告 degraded 与错误信息
            dead_thread = Thread(target=lambda: None)
            dead_thread.start()
            dead_thread.join(timeout=2)
            bus = EventBus()
            app = create_api_app(
                root, token="test-secret-token-123456", bus=bus,
                scheduler_thread=dead_thread,
                scheduler_error=[RuntimeError("scheduler crashed")],
            )
            status, health = asyncio.run(api_request(app, "/api/v1/health"))
            self.assertEqual(status, 200)
            self.assertEqual(health["status"], "degraded")
            self.assertFalse(health["scheduler_alive"])
            self.assertIn("scheduler crashed", health["scheduler_error"])

            # #13: 模拟成交写入 fill 后，状态变化检查必须发布 accounts_updated 事件
            published = []
            prev = _snapshot_event_state(ledger)
            day = date(2026, 12, 10)
            rule = Rule("SH.510300", "r1", day, day, "合成", False)
            t = datetime(2026, 12, 10, 9, 30, tzinfo=SHANGHAI)
            ledger.submit("acct", "s1", "SH.510300", "buy", 100, Decimal("10.1"), t - timedelta(seconds=1), t, t + timedelta(minutes=5), rule)
            ledger.process_open("acct", "SH.510300", Decimal("10"), Decimal("9"), Decimal("11"), True, False, t, "r1", rule)
            _emit_state_changes(ledger, prev, lambda evt, payload: published.append((evt, payload)))
            self.assertTrue(any(evt == "accounts_updated" for evt, _ in published))

    def test_snapshot_field_validation_concurrent_import_persistent_idempotency_and_last_final_date(self):
        import hashlib
        from concurrent.futures import ThreadPoolExecutor
        from etflab.snapshots_service import import_snapshot_bytes, validate_and_inspect_snapshot

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            bus = EventBus()
            app = create_api_app(root, token="test-secret-token-123456", bus=bus)

            # #17: open_verified=True 但缺少 reference 字段的快照不得通过导入校验
            bad_snap = sample_snapshot_payload()
            del bad_snap["sessions"][0]["market"]["SH.510300"]["reference"]
            st, err = asyncio.run(api_request(
                app, "/api/v1/snapshots/import", "POST",
                json.dumps(bad_snap).encode("utf-8"),
                extra_headers={"X-Filename": "missing-ref.json"},
            ))
            self.assertEqual(st, 422)
            self.assertIn("file", err["field_errors"])

            # #18: 并发同名导入不同内容快照时，两份文件必须都原子保留且内容各自完整
            snap_a = sample_snapshot_payload()
            snap_b = sample_snapshot_payload()
            snap_b["sessions"][0]["market"]["SH.510300"]["close"] = "10.25"
            bytes_a = json.dumps(snap_a).encode("utf-8")
            bytes_b = json.dumps(snap_b).encode("utf-8")
            snaps_dir = root / "snapshots"
            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(import_snapshot_bytes, snaps_dir, "concurrent.json", bytes_a)
                f2 = pool.submit(import_snapshot_bytes, snaps_dir, "concurrent.json", bytes_b)
                r1, r2 = f1.result(), f2.result()
            self.assertNotEqual(r1["filename"], r2["filename"])
            saved_hashes = {
                validate_and_inspect_snapshot(snaps_dir / r1["filename"])["sha256"],
                validate_and_inspect_snapshot(snaps_dir / r2["filename"])["sha256"],
            }
            self.assertEqual(
                saved_hashes,
                {hashlib.sha256(bytes_a).hexdigest(), hashlib.sha256(bytes_b).hexdigest()},
            )

            # #19: 重建 API 应用后，相同 client_request_id + 同参数应去重，同 ID 异参数应拒绝
            good_raw = json.dumps(sample_snapshot_payload()).encode("utf-8")
            st, imp = asyncio.run(api_request(
                app, "/api/v1/snapshots/import", "POST", good_raw,
                extra_headers={"X-Filename": "persist.json"},
            ))
            self.assertEqual(st, 200)
            req_body = {
                "snapshot": imp["snapshot"]["filename"],
                "mode": "daily",
                "strategy": "monthly",
                "first": "2026-05-06",
                "last": "2026-05-07",
                "capital_cents": 10_000_000,
                "slippage_bps": 5,
                "client_request_id": "durable-req-001",
            }
            st, first_job = asyncio.run(api_request(app, "/api/v1/studies", "POST", req_body))
            self.assertEqual(st, 200)
            self.assertFalse(first_job["deduplicated"])

            # 模拟重启：全新创建 API 实例
            restarted_app = create_api_app(root, token="test-secret-token-123456", bus=EventBus())
            st, dup_job = asyncio.run(api_request(restarted_app, "/api/v1/studies", "POST", req_body))
            self.assertEqual(st, 200)
            self.assertTrue(dup_job["deduplicated"])
            self.assertEqual(dup_job["job_id"], first_job["job_id"])

            st, conflict = asyncio.run(api_request(
                restarted_app, "/api/v1/studies", "POST", {**req_body, "strategy": "trend"}
            ))
            self.assertEqual(st, 422)
            self.assertIn("client_request_id", conflict["field_errors"])

            # #20: 存在缺失交易日时，首页 recent_studies 与列表返回 last_final_date 与 missing_days_count
            partial_marks = [dict(day="2026-05-06", cash=10_000_000, holdings=0, receivable=0, final=1)]
            partial_metrics = performance(partial_marks, ["2026-05-06", "2026-05-07"], 10_000_000, [], 0)
            with ledger.transaction() as db:
                db.execute(
                    "UPDATE study_job SET state='done', result=? WHERE id=?",
                    (json.dumps({"strategy": partial_metrics, "benchmark": partial_metrics}), first_job["job_id"]),
                )
            st, dash = asyncio.run(api_request(restarted_app, "/api/v1/dashboard"))
            self.assertEqual(st, 200)
            self.assertEqual(dash["recent_studies"][0]["last_final_date"], "2026-05-06")
            self.assertEqual(dash["recent_studies"][0]["missing_days_count"], 1)

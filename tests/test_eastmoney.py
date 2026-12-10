import base64
import hashlib
import json
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from etflab.admission import expected_starts
from etflab.audit import audit_online
from etflab.domain import SHANGHAI, SUPPORTED, Rule
from etflab.eastmoney import URL, normalize
from etflab.ledger import Ledger
from etflab.online import _observations, observe_market_quality
from etflab.service import scheduler_tick

DAY = date(2026, 12, 10)


def response(symbol, start, code=None, started_seconds=1, close="10.000"):
    end = start + timedelta(minutes=5)
    row = f"{end:%Y-%m-%d %H:%M:%S},10.000,{close},10.10,9.90,400,400000,0,0,0,0"
    body = json.dumps({"rc": 0, "data": {"code": code or symbol.split(".")[1], "klines": [row]}}).encode()
    return {"security": symbol, "source": URL, "status": 200,
            "started": (end + timedelta(seconds=started_seconds)).isoformat(),
            "received": (end + timedelta(seconds=2)).isoformat(),
            "body_b64": base64.b64encode(body).decode()}


def inputs(symbol, start):
    day = start.date()
    earlier = datetime.combine(day, time(9), SHANGHAI).isoformat()
    contract = {"source": URL, "timestamp": "end", "shares_per_unit": 100, "completed_after_end": True,
                "verified_at": earlier, "first_day": str(day), "last_day": str(day),
                "timing_evidence": "合成字段测试", "volume_evidence": "合成字段测试",
                "retention_evidence": "合成字段测试", "completion_evidence": "合成字段测试"}
    references = {symbol: {"available": earlier, "lower": "9", "upper": "11",
                           "verified": True, "active": True, "source": "合成参考价测试"}}
    statuses = {start.isoformat(): {symbol: {"available": (start + timedelta(minutes=5)).isoformat(),
                                             "verified": True, "halted": False, "source": "合成状态测试"}}}
    return contract, references, statuses


class EastmoneyTest(unittest.TestCase):
    def test_normalization_requires_actual_post_close_validation(self):
        start = expected_starts(DAY)[0]
        symbol = SUPPORTED[0]
        contract, refs, status = inputs(symbol, start)
        end = start + timedelta(minutes=5)
        raw = response(symbol, start)

        def run(payload=raw, statuses=status, lag=7):
            return normalize(payload, contract, DAY, refs, statuses, lambda: end + timedelta(seconds=lag))

        rows, rejected = run()
        self.assertFalse(rejected)
        self.assertEqual(rows[0]["volume"], 40000)
        self.assertEqual(rows[0]["received"], (end + timedelta(seconds=2)).isoformat())
        self.assertEqual(rows[0]["available"], (end + timedelta(seconds=7)).isoformat())
        self.assertEqual(rows[0]["raw_sha256"], hashlib.sha256(base64.b64decode(raw["body_b64"])).hexdigest())
        self.assertEqual(run(response(symbol, start, started_seconds=-1))[0], [])
        self.assertEqual(run(statuses={})[0], [])
        self.assertEqual(run(lag=31)[0], [])
        with self.assertRaisesRegex(ValueError, "证券代码"):
            run(response(symbol, start, code="159934"))
        contract["retention_evidence"] = None
        with self.assertRaisesRegex(ValueError, "留存"):
            run()

    def test_quality_uses_first_valid_persisted_observation(self):
        sessions = [DAY + timedelta(days=days) for days in (0, 1, 4)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "observations"
            folder.mkdir()
            for session in sessions:
                lines = []
                for symbol in SUPPORTED:
                    for start in expected_starts(session):
                        contract, refs, statuses = inputs(symbol, start)
                        now = start + timedelta(minutes=5, seconds=10)
                        rows, _ = normalize(response(symbol, start), contract, session, refs, statuses, lambda: now)
                        lines.extend(rows)
                (folder / f"{session}.jsonl").write_text(
                    "".join(json.dumps(row) + "\n" for row in lines) + "{未完成")
            data = {"source": URL, "calendar": [str(day) for day in sessions], "calendar_source": "合成日历"}
            quality = observe_market_quality(root, data, sessions)
            self.assertEqual(quality["status"], "pass")
            self.assertEqual(quality["symbols"][SUPPORTED[0]]["qualified"], 18)
            self.assertEqual(quality["symbols"][SUPPORTED[0]]["p95_seconds"], 10)
            self.assertEqual(observe_market_quality(root, data, sessions[1:])["status"], "unverified")

    def test_three_day_audit_requires_raw_trade_evidence(self):
        proof = [DAY + timedelta(days=offset) for offset in (0, 1, 4)]
        live = [DAY + timedelta(days=offset) for offset in (5, 6, 7)]
        stable = [live[-1] + timedelta(days=offset) for offset in range(1, 31)
                  if (live[-1] + timedelta(days=offset)).weekday() < 5][:20]
        symbol = SUPPORTED[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            captured = root / "observations"
            captured.mkdir()
            days = {}
            for day in proof + live + stable:
                references = {}
                for security in SUPPORTED:
                    _, verified, _ = inputs(security, expected_starts(day)[0])
                    for ref in verified.values():
                        ref["reference"] = "10"
                    references.update(verified)
                days[str(day)] = {"references": references}
            (root / "online-feed.json").write_text(json.dumps({
                "calendar": [str(day) for day in proof + live + stable],
                "calendar_source": "合成日历", "source": URL,
                "admission_sessions": [str(day) for day in proof],
                "days": days,
            }))
            archive = root / "raw.jsonl"
            original = []
            normalized_by_date = {}
            for day in proof + live + stable:
                records = []
                for security in SUPPORTED:
                    for start in expected_starts(day):
                        contract, refs, statuses = inputs(security, start)
                        item = response(security, start)
                        item["retention_evidence"] = "合成授权证明"
                        original.append(item)
                        now = start + timedelta(minutes=5, seconds=10)
                        rows, _ = normalize(item, contract, day, refs, statuses, lambda: now)
                        records.extend(rows)
                normalized_by_date[day] = records
                (captured / f"{day}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in records))

            ledger = Ledger(root / "online.db")
            ledger.initialize()
            ledger.create_account("test", 1_000_000)
            bar = next(item.bar for item in _observations(normalized_by_date[live[0]])
                       if item.bar.security == symbol and item.bar.start.hour == 10)
            rule = Rule(symbol, "test", live[0], live[-1], "合成规则", False)
            ledger.submit("test", "test-signal", symbol, "buy", 400, Decimal("10.100"),
                          bar.start - timedelta(seconds=1), bar.start, bar.end, rule)
            ledger.process_bar("test", bar, bar.available, rule)
            with ledger.transaction() as db:
                for day in live + stable:
                    db.execute("INSERT INTO operation VALUES('reconcile','test',?,'postclose','通过')", (str(day),))
                    for security in SUPPORTED:
                        for start in expected_starts(day):
                            db.execute("INSERT INTO operation VALUES('window','test',?,?,'测试')",
                                       (str(day), f"{security} {start:%H:%M}"))
            archive.write_text("".join(json.dumps(row) + "\n" for row in original))
            for day in live:
                scheduler_tick(ledger, datetime.combine(day, time(16), SHANGHAI))
            after_close = audit_online(root, live, ["test"], [archive])
            self.assertEqual(after_close["status"], "unverified")
            self.assertEqual(after_close["missing_intraday_heartbeat"], [str(day) for day in live])
            for day in live + stable:
                scheduler_tick(ledger, datetime.combine(day, time(9, 45), SHANGHAI))
                scheduler_tick(ledger, datetime.combine(day, time(10, 6), SHANGHAI))
            report = audit_online(root, live, ["test"], [archive])
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["fills"], 1)
            thin_archive = root / "thin.jsonl"
            omitted_dates = tuple(str(day) for day in live[1:])
            thin_archive.write_text("".join(json.dumps(row) + "\n" for row in original
                                           if not row["received"].startswith(omitted_dates)))
            thin = audit_online(root, live, ["test"], [thin_archive])
            self.assertEqual(thin["status"], "unverified")
            self.assertEqual(thin["fills"], 1)
            self.assertEqual(thin["missing_daily_raw"], list(omitted_dates))
            missing = audit_online(root, stable, ["test"], [archive], stable=True)
            self.assertEqual(missing["status"], "unverified")
            self.assertIn("三日在线闭环", missing["reason"])
            checked = audit_online(root, stable, ["test"], [archive], stable=True,
                                   launch_sessions=live, launch_accounts=["test"])
            self.assertEqual(checked["status"], "pass")
            self.assertEqual(checked["launch"]["status"], "pass")
            self.assertEqual(checked["market"]["symbols"][symbol]["qualified"], 120)
            archive.write_text("".join(json.dumps(row) + "\n" for row in original
                                       if not (row["security"] == symbol
                                               and row["received"] == (bar.end + timedelta(seconds=2)).isoformat())))
            report = audit_online(root, live, ["test"], [archive])
            self.assertEqual(report["status"], "unverified")
            self.assertEqual(len(report["untraceable_or_late_fills"]), 1)

            # #10: 三日审计在行情质量 fail（仅 3/18 根 Bar）或缺少卖出窗口心跳时不得 pass
            feed_path = root / "online-feed.json"
            feed_data = json.loads(feed_path.read_text())
            sparse_archive = root / "sparse.jsonl"
            kept = []
            # 先保留 3 日准入的全部，但对 live 3 日每只标的每天仅保留 1 根买入窗口 Bar（共 3/18 根）
            for row in original:
                row_day = row["received"][:10]
                if row_day not in {str(d) for d in live} or "T10:05:" in row["received"]:
                    kept.append(row)
            sparse_archive.write_text("".join(json.dumps(r) + "\n" for r in kept))
            # 更新 observations 以反映只有 3/18 根
            for d in live:
                obs_file = root / "observations" / f"{d}.jsonl"
                obs_rows = [json.loads(line) for line in obs_file.read_text().splitlines() if line.strip()]
                obs_file.write_text("".join(json.dumps(r) + "\n" for r in obs_rows if "T10:05:" in r["received"]))
            sparse_report = audit_online(root, live, ["test"], [sparse_archive])
            self.assertEqual(sparse_report["market"]["status"], "fail")
            self.assertNotEqual(sparse_report["status"], "pass")

            # 恢复完整 observations 并验证缺少卖出窗口心跳时三日审计不通过
            for d in live:
                obs_file = root / "observations" / f"{d}.jsonl"
                obs_file.write_text("".join(json.dumps(r) + "\n" for r in normalized_by_date[d]))
            with ledger.transaction() as db:
                db.execute("DELETE FROM operation WHERE kind='heartbeat' AND slot='sell' AND day=?", (str(live[0]),))
            missing_sell_hb = audit_online(root, live, ["test"], [archive])
            self.assertIn(str(live[0]), missing_sell_hb["missing_intraday_heartbeat"])
            self.assertNotEqual(missing_sell_hb["status"], "pass")

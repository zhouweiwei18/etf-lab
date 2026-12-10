import json
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from etflab.ledger import Ledger
from etflab.study import run_daily, run_study


class DailyStudyTest(unittest.TestCase):
    def test_month_end_to_next_open_and_parallel_benchmark(self):
        symbol = "SH.510300"
        sessions = []
        for day, close in [("2026-04-30", "10"), ("2026-05-06", "10.20"), ("2026-05-07", "10.30")]:
            sessions.append({
                "day": day, "verified": True, "market": {symbol: {
                    "open": "10", "open_verified": True, "tradable": True,
                    "reference": "10", "lower": "9", "upper": "11",
                    "close": close, "adjusted": close, "verified": True, "available": day + "T16:00:00+08:00",
                }},
            })
        payload = {
            "listed": {symbol: "2012-05-28"}, "unsupported_actions": [], "sessions": sessions,
            "rules": {symbol: [{"version": "test", "start": "2026-01-01", "end": "2026-12-31",
                                "source": "合成", "same_day_sell": False, "lot": 100, "tick": "0.001",
                                "fee_bps": 3, "min_fee": 500}]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            file = folder / "frozen.json"
            file.write_text(json.dumps(payload))
            database = folder / "study.db"
            result = run_daily(file, database, "monthly", date(2026, 5, 6), date(2026, 5, 7))
            replay = run_daily(file, folder / "repeat.db", "monthly", date(2026, 5, 6), date(2026, 5, 7))
            self.assertEqual(result, replay)
            self.assertEqual(result["strategy"]["final_days"], 2)
            self.assertEqual(result["strategy"]["fees_cents"], 500)
            ledger = Ledger(database)
            expected_at = "2026-05-06T01:30:00.000000+00:00"
            self.assertEqual(ledger.rows("""
                SELECT o.account,f.qty,f.price,f.bar FROM fill f JOIN orders o ON f.order_id=o.id ORDER BY o.account
            """), [{"account": "benchmark", "qty": 9800, "price": "10.005", "bar": expected_at},
                   {"account": "strategy", "qty": 400, "price": "10.005", "bar": expected_at}])
            self.assertEqual(ledger.rows("SELECT count(*) n FROM signal"), [{"n": 1}])
            sessions[1]["market"][symbol]["open_available"] = "2026-05-06T15:00:00+08:00"
            file.write_text(json.dumps(payload))
            delayed = folder / "delayed.db"
            delayed_res = run_daily(file, delayed, "monthly", date(2026, 5, 6), date(2026, 5, 7))
            self.assertEqual(
                Ledger(delayed).rows("SELECT o.account FROM fill f JOIN orders o ON o.id=f.order_id WHERE o.account='strategy'"),
                [],
            )
            self.assertEqual(delayed_res["benchmark"]["entry_day"], "2026-05-07")
            sessions[1]["market"][symbol].update(reference_verified=True, minutes=[
                {"end": "2026-05-06T10:05:00+08:00", "low": "9.99", "high": "10.01",
                 "close": "10", "volume": 40000, "status_known": True, "complete": True}
            ])
            file.write_text(json.dumps(payload))
            database = folder / "replay.db"
            result = run_study(file, database, "monthly", date(2026, 5, 6), date(2026, 5, 7), minute=True)
            self.assertEqual(result["strategy"]["fill_rate"], 1.0)
            coverage = result["minute_coverage"][symbol]
            self.assertEqual((coverage["expected"], coverage["qualified"], coverage["inferred_input"]), (12, 1, 1))
            self.assertIn("2026-05-06T10:05:00+08:00", coverage["missing_or_unusable"])
            self.assertEqual(Ledger(database).rows("SELECT qty,bar FROM fill ORDER BY order_id"),
                             [{"qty": 400, "bar": "2026-05-06T02:00:00.000000+00:00"}] * 2)

            first, = sessions[1]["market"][symbol]["minutes"]
            sessions[1]["market"][symbol]["minutes"].extend([
                {**first, "close": "10.003", "revision": "conflict-at-same-time"},
                {**first, "end": "2026-05-06T10:06:00+08:00", "revision": "off-grid"},
                {**first, "end": "2026-05-06T10:10:00+08:00", "status_known": "false", "revision": "unknown"},
                {**first, "end": "2026-05-06T10:15:00+08:00", "revision": "first-qualified"},
                {**first, "end": "2026-05-06T10:15:00+08:00", "close": "10.001",
                 "available": "2026-05-06T10:15:06+08:00", "revision": "later-correction"},
            ])
            file.write_text(json.dumps(payload))
            with_conflict = folder / "with-conflict.db"
            result = run_study(file, with_conflict, "monthly", date(2026, 5, 6), date(2026, 5, 7), minute=True)
            self.assertEqual(result["minute_coverage"][symbol]["qualified"], 1)
            self.assertEqual(Ledger(with_conflict).rows("SELECT DISTINCT revision FROM fill"),
                             [{"revision": "first-qualified"}])

    def test_dividend_from_before_the_study_does_not_credit_a_new_account(self):
        symbol = "SH.510300"
        sessions = []
        for day, stage in (("2026-01-16", "registered"), ("2026-01-19", "receivable"),
                           ("2026-01-27", "paid")):
            sessions.append({"day": day, "verified": True, "market": {}, "cash_events": [
                {"id": "div", "security": symbol, "stage": stage, "per_share": "0.123"}
            ]})
        payload = {"listed": {symbol: "2012-05-28"}, "rules": {}, "unsupported_actions": [], "sessions": sessions}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            file = folder / "frozen.json"
            for minute in (False, True):
                file.write_text(json.dumps(payload))
                database = folder / f"known-registration-{minute}.db"
                run_study(file, database, "monthly", date(2026, 1, 19), date(2026, 1, 27), minute=minute)
                self.assertEqual(Ledger(database).rows("SELECT * FROM entitlement"), [])
            payload["sessions"] = sessions[1:]
            file.write_text(json.dumps(payload))
            database = folder / "snapshot-starts-after-registration.db"
            run_daily(file, database, "monthly", date(2026, 1, 19), date(2026, 1, 27))
            self.assertEqual(Ledger(database).rows("SELECT * FROM entitlement"), [])

    def test_cash_dividend_effective_time_and_independent_benchmark(self):
        symbol = "SH.510300"
        base_market = {
            symbol: {
                "open": "10", "open_verified": True, "tradable": True,
                "reference": "10", "lower": "9", "upper": "11",
                "close": "10", "adjusted": "10", "verified": True,
            }
        }
        # #03: 现金分红下午 15:30 才到账，早盘 09:30 买入时不可提前动用该笔分红现金（使用动量策略，receivable 计入 NAV 但 cash 未到账）
        rule = [{"version": "test", "start": "2026-01-01", "end": "2026-12-31",
                 "source": "合成", "same_day_sell": False, "lot": 100, "tick": "0.001",
                 "fee_bps": 3, "min_fee": 500}]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            # 构造 125 个递增交易日预热（到 2026-04-24 周五生成建仓信号，2026-04-27 买入，2026-04-29 登记，2026-04-30 除息，2026-05-01 周五生成调仓信号，2026-05-06 买入）
            from datetime import timedelta
            cal_days = []
            d = date(2025, 10, 20)
            while len(cal_days) < 126:
                if d.weekday() < 5 and not (d.month == 5 and d.day in (1, 4, 5)):
                    cal_days.append(d)
                d += timedelta(days=1)
            # 确保最后几天落在 2026-04-29, 2026-04-30(周四), 2026-05-06(周三) — 用固定末尾日期更清晰：
            warmup_days = []
            d = date(2025, 10, 1)
            while d < date(2026, 4, 24):
                if d.weekday() < 5:
                    warmup_days.append(d)
                d += timedelta(days=1)
            tail_days = [
                date(2026, 4, 24),  # 周五：产生首次动量信号
                date(2026, 4, 27),  # 周一：买入
                date(2026, 4, 29),  # 周三：分红登记日
                date(2026, 4, 30),  # 周四：除息应收日（receivable 计入 NAV，但无现金）
                date(2026, 5, 1),   # 周五：跨周信号日（此时价格上涨使目标仓位扩大）
                date(2026, 5, 6),   # 下周三：现金发放日（paid）
            ]
            all_days = warmup_days + tail_days

            def build_sessions(paid_effective):
                sessions = []
                for idx, cur in enumerate(all_days):
                    px = Decimal("10.00") + Decimal(idx) * Decimal("0.01")
                    row = {
                        "open": str(px), "open_verified": True, "tradable": True,
                        "reference": str(px), "lower": str(px - Decimal("1")), "upper": str(px + Decimal("1")),
                        "close": str(px), "adjusted": str(px), "verified": True,
                        "available": f"{cur.isoformat()}T16:00:00+08:00",
                    }
                    events = []
                    if cur == date(2026, 4, 29):
                        events.append({"id": "d1", "security": symbol, "stage": "registered",
                                       "per_share": "6.00", "effective": "2026-04-29T15:30:00+08:00"})
                    elif cur == date(2026, 4, 30):
                        events.append({"id": "d1", "security": symbol, "stage": "receivable",
                                       "per_share": "6.00", "effective": "2026-04-30T09:00:00+08:00"})
                    elif cur == date(2026, 5, 6):
                        events.append({"id": "d1", "security": symbol, "stage": "paid",
                                       "per_share": "6.00", "effective": paid_effective})
                    sessions.append({"day": cur.isoformat(), "verified": True, "market": {symbol: row}, "cash_events": events})
                return sessions

            qty_by_mode = {}
            for label, eff in (("afternoon", "2026-05-06T15:30:00+08:00"), ("morning", "2026-05-06T09:00:00+08:00")):
                snap = folder / f"{label}.json"
                snap.write_text(json.dumps({
                    "listed": {symbol: "2012-05-28"}, "unsupported_actions": [],
                    "rules": {symbol: rule}, "sessions": build_sessions(eff),
                }))
                db = folder / f"{label}.db"
                run_daily(snap, db, "momentum", date(2026, 4, 24), date(2026, 5, 6), initial=1_000_000)
                may_fill = Ledger(db).rows(
                    "SELECT COALESCE(SUM(f.qty), 0) AS qty FROM fill f JOIN orders o ON o.id=f.order_id "
                    "WHERE o.account='strategy' AND o.day='2026-05-06'"
                )[0]["qty"]
                qty_by_mode[label] = may_fill
            self.assertEqual(qty_by_mode, {"afternoon": 200, "morning": 300})

            # #04: 首日开盘涨停/超限价或趋势策略无预热信号时，基准仍独立建仓并披露 entry_day
            no_signal_sessions = [
                {"day": "2026-05-06", "verified": True, "market": {
                    symbol: {**base_market[symbol], "open": "11.50", "available": "2026-05-06T16:00:00+08:00"}
                }},
                {"day": "2026-05-07", "verified": True, "market": {
                    symbol: {**base_market[symbol], "open": "10.00", "available": "2026-05-07T16:00:00+08:00"}
                }},
            ]
            snap_bm = folder / "bm.json"
            snap_bm.write_text(json.dumps({
                "listed": {symbol: "2012-05-28"}, "unsupported_actions": [],
                "rules": {symbol: rule}, "sessions": no_signal_sessions,
            }))
            res_bm = run_daily(snap_bm, folder / "bm.db", "trend", date(2026, 5, 6), date(2026, 5, 7))
            self.assertEqual(res_bm["benchmark"]["entry_day"], "2026-05-07")
            self.assertGreater(res_bm["benchmark"]["invested_ratio"], 0.9)

            # #08: 显式 available_inferred=True 必须计入 inferred_input
            inferred_snap = folder / "inferred.json"
            inferred_snap.write_text(json.dumps({
                "listed": {symbol: "2012-05-28"}, "unsupported_actions": [],
                "rules": {symbol: rule},
                "sessions": [
                    {"day": "2026-04-30", "verified": True, "market": {
                        symbol: {**base_market[symbol], "available": "2026-04-30T16:00:00+08:00"}
                    }},
                    {"day": "2026-05-06", "verified": True, "market": {
                        symbol: {
                            **base_market[symbol],
                            "reference_verified": True,
                            "available": "2026-05-06T16:00:00+08:00",
                            "minutes": [{
                                "end": "2026-05-06T10:05:00+08:00",
                                "available": "2026-05-06T10:05:05+08:00",
                                "available_inferred": True,
                                "low": "9.99", "high": "10.01", "close": "10.00",
                                "volume": 10000, "status_known": True, "complete": True,
                            }],
                        }
                    }},
                ],
            }))
            res_inf = run_study(inferred_snap, folder / "inf.db", "monthly", date(2026, 5, 6), date(2026, 5, 6), minute=True)
            self.assertEqual(res_inf["minute_coverage"][symbol]["qualified"], 1)
            self.assertEqual(res_inf["minute_coverage"][symbol]["inferred_input"], 1)

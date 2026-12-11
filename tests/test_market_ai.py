import asyncio
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from etflab.ai_predictor import (
    _predict_at_index,
    backfill_forecasts,
    list_forecasts,
    predict_symbol,
    record_quant_forecast_if_needed,
)
from etflab.api import create_api_app
from etflab.deepseek_client import DeepSeekError, analyze_symbol, diagnose_study
from etflab.domain import SHANGHAI
from etflab.events import EventBus
from etflab.ledger import Ledger
from etflab.public_market import (
    clear_market_cache,
    fetch_daily_klines,
    fetch_intraday_minute,
    fetch_realtime_quotes,
    normalize_symbol,
    sync_public_snapshot,
)
from etflab.study import run_study
from tests.test_api import api_request


def _synthetic_klines(count: int = 180, start_day: date = date(2025, 10, 1)) -> list[dict]:
    rows = []
    day = start_day
    price = 4.000
    while len(rows) < count:
        if day.weekday() < 5:
            drift = 0.008 if (len(rows) % 7) in (0, 1, 2, 3) else -0.006
            price = max(2.0, round(price * (1.0 + drift), 3))
            op = round(price * 0.998, 3)
            hi = round(price * 1.006, 3)
            lo = round(price * 0.994, 3)
            rows.append({
                "day": day.isoformat(),
                "open": op,
                "close": price,
                "high": hi,
                "low": lo,
                "adjusted_open": op,
                "adjusted_close": price,
                "adjusted_high": hi,
                "adjusted_low": lo,
                "volume": 1_000_000 + (len(rows) % 10) * 150_000,
                "ma20": price,
                "ma60": price,
                "ma120": price,
            })
        day += timedelta(days=1)
    return rows


class MarketAITests(unittest.TestCase):
    def setUp(self):
        clear_market_cache()

    def test_symbol_normalization_and_public_parsers(self):
        self.assertEqual(normalize_symbol("510300"), "SH.510300")
        self.assertEqual(normalize_symbol("sz159934"), "SZ.159934")
        self.assertEqual(normalize_symbol("SH.510880"), "SH.510880")
        with self.assertRaises(ValueError):
            normalize_symbol("bad")

        qt_payload = (
            'v_sh510300="1~沪深300ETF~510300~4.123~4.069~4.076~5698345~0~0~4.123~10~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~'
            '20261210120548~0.054~1.33~4.135~4.069~x~5698345~233766~0~0~0~0~0~0~0~0~0~4.476~3.662";\n'
        )
        minute_payload = json.dumps({
            "data": {
                "sh510300": {
                    "data": {
                        "date": "20261210",
                        "data": ["0930 4.076 44199 18015512.18", "0931 4.080 54199 22100000.00"],
                    }
                }
            }
        })
        kline_unadj = json.dumps({
            "data": {"sh510300": {"day": [
                ["2026-12-08", "4.070", "4.088", "4.095", "4.060", "100000"],
                ["2026-12-09", "4.071", "4.069", "4.080", "4.056", "120000"],
            ]}}
        })
        kline_qfq = json.dumps({
            "data": {"sh510300": {"qfqday": [
                ["2026-12-08", "4.070", "4.088", "4.095", "4.060", "100000"],
                ["2026-12-09", "4.071", "4.069", "4.080", "4.056", "120000"],
            ]}}
        })

        def fake_get(url, *, encoding="utf-8", timeout=8.0):
            if "qt.gtimg.cn" in url:
                return qt_payload
            if "minute/query" in url:
                return minute_payload
            if url.endswith(",qfq"):
                return kline_qfq
            return kline_unadj

        with patch("etflab.public_market._http_get", side_effect=fake_get):
            quotes = fetch_realtime_quotes(["SH.510300"])
            self.assertAlmostEqual(quotes["SH.510300"]["price"], 4.123)
            self.assertAlmostEqual(quotes["SH.510300"]["upper_limit"], 4.476)

            intraday = fetch_intraday_minute("510300")
            self.assertEqual(intraday["date"], "2026-12-10")
            self.assertEqual(len(intraday["points"]), 2)
            self.assertEqual(intraday["points"][1]["volume_lots"], 10000)

            klines = fetch_daily_klines("510300", count=10)
            self.assertEqual(len(klines), 2)
            self.assertEqual(klines[0]["day"], "2026-12-08")

    def test_sync_public_snapshot_produces_runnable_study(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snaps_dir = root / "snapshots"
            klines = _synthetic_klines(count=150, start_day=date(2025, 9, 1))
            # 包含 2025-09-19 以验证被自动过滤避开
            first_day_after = next(row["day"] for row in klines if row["day"] > "2025-09-19")
            sample_day = klines[-2]["day"]
            sample_close = klines[-2]["close"]
            sina_5m = {
                sample_day: [
                    {
                        "day": f"{sample_day} 10:05:00",
                        "open": f"{sample_close:.3f}",
                        "high": f"{sample_close * 1.01:.3f}",
                        "low": f"{sample_close * 0.99:.3f}",
                        "close": f"{sample_close:.3f}",
                        "volume": "50000",
                    }
                ]
            }

            with patch("etflab.public_market.fetch_daily_klines", return_value=klines), \
                 patch("etflab.public_market.fetch_sina_5m", return_value=sina_5m):
                info = sync_public_snapshot(
                    snaps_dir,
                    days=140,
                    include_minutes=True,
                    now=datetime(2026, 12, 10, 16, 0, tzinfo=SHANGHAI),
                )

            self.assertTrue(info["valid"])
            self.assertGreaterEqual(info["first_day"], first_day_after)
            self.assertTrue(info["has_minutes"])
            self.assertIn("SH.510300", info["listed"])
            self.assertIn("SZ.159934", info["listed"])

            snap_path = snaps_dir / info["filename"]
            study_res = run_study(
                snap_path,
                root / "study.db",
                "monthly",
                date.fromisoformat(info["sessions"][-15]),
                date.fromisoformat(info["sessions"][-1]),
            )
            self.assertIsNotNone(study_res["strategy"]["cumulative_return"])

    def test_public_market_rejects_missing_qfq_and_sync_fixes_limits_dividends_and_missing_days(self):
        # #07: 前复权缺失时不得静默退化为原始价格
        unadj_only = json.dumps({"data": {"sh510300": {"day": [
            ["2026-01-16", "10.000", "10.000", "10.050", "9.950", "100000"],
        ]}}})
        empty_qfq = json.dumps({"data": {"sh510300": {"day": [
            ["2026-01-16", "10.000", "10.000", "10.050", "9.950", "100000"],
        ], "qfqday": []}}})

        def fake_missing_qfq(url, *, encoding="utf-8", timeout=8.0):
            return empty_qfq if url.endswith(",qfq") else unadj_only

        from etflab.public_market import PublicMarketError
        with patch("etflab.public_market._http_get", side_effect=fake_missing_qfq):
            with self.assertRaises(PublicMarketError):
                fetch_daily_klines("SH.510300", count=5, bypass_cache=True)

        # #01, #02, #06, #08: 分红事件、盘前价限不混入事后极值、单标缺失不抹日历、分钟推定来源标记
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snaps_dir = root / "snapshots"
            sh_days = [
                {"day": "2026-01-15", "open": 10.0, "close": 10.0, "high": 10.05, "low": 9.95,
                 "adjusted_open": 9.877, "adjusted_close": 9.877, "adjusted_high": 9.926, "adjusted_low": 9.828, "volume": 1000},
                {"day": "2026-01-16", "open": 10.0, "close": 10.0, "high": 10.05, "low": 9.95,
                 "adjusted_open": 9.877, "adjusted_close": 9.877, "adjusted_high": 9.926, "adjusted_low": 9.828, "volume": 1000},
                # 除息日：分红 0.123，原始收盘从 10.000 降至 9.877，前复权保持 9.877
                {"day": "2026-01-19", "open": 9.877, "close": 9.877, "high": 12.500, "low": 9.800,
                 "adjusted_open": 9.877, "adjusted_close": 9.877, "adjusted_high": 12.500, "adjusted_low": 9.800, "volume": 1000},
                {"day": "2026-01-27", "open": 9.900, "close": 9.950, "high": 9.980, "low": 9.880,
                 "adjusted_open": 9.900, "adjusted_close": 9.950, "adjusted_high": 9.980, "adjusted_low": 9.880, "volume": 1000},
            ]
            # SZ.159934 故意缺少 2026-01-19 行情，且自身无分红除权，验证 #06 不抹掉 SH.510300 当天记录
            sz_days = [
                {**row, "adjusted_open": row["open"], "adjusted_close": row["close"],
                 "adjusted_high": row["high"], "adjusted_low": row["low"]}
                for row in sh_days if row["day"] != "2026-01-19"
            ]

            def fake_klines(sym, *, count=360, bypass_cache=False):
                return sh_days if sym == "SH.510300" else sz_days

            sina_5m = {
                "2026-01-19": [
                    {"day": "2026-01-19 10:05:00", "open": "9.877", "high": "9.920", "low": "9.850", "close": "9.900", "volume": "2000"}
                ]
            }
            with patch("etflab.public_market.fetch_daily_klines", side_effect=fake_klines), \
                 patch("etflab.public_market.fetch_sina_5m", return_value=sina_5m):
                # 15:30 同步时，2026-01-27 的 17:00 盘后记录尚未可用，不应写入快照 (#02)
                info_midday = sync_public_snapshot(
                    snaps_dir, days=10, include_minutes=True,
                    now=datetime(2026, 1, 27, 15, 30, tzinfo=SHANGHAI),
                )
                self.assertEqual(info_midday["last_day"], "2026-01-19")

                # 收盘后 17:30 同步完整快照
                info = sync_public_snapshot(
                    snaps_dir, days=10, include_minutes=True,
                    now=datetime(2026, 1, 27, 17, 30, tzinfo=SHANGHAI),
                )
            snap = json.loads((snaps_dir / info["filename"]).read_text())
            by_day = {s["day"]: s for s in snap["sessions"]}
            # #06: 2026-01-19 仍在日历中，SH.510300 存在而 SZ.159934 缺失，session.verified 为 False
            self.assertIn("2026-01-19", by_day)
            self.assertFalse(by_day["2026-01-19"]["verified"])
            self.assertIn("SH.510300", by_day["2026-01-19"]["market"])
            self.assertNotIn("SZ.159934", by_day["2026-01-19"]["market"])
            # #02: 尽管当日最高价为 12.500，盘前涨停价限仅基于除息参考价 9.877 计算（round_ceil(9.877*1.1) = 10.865）
            ex_row = by_day["2026-01-19"]["market"]["SH.510300"]
            self.assertEqual(ex_row["reference"], "9.877")
            self.assertEqual(ex_row["upper"], "10.865")
            # #08: 推定分钟到达时间显式标记 available_inferred=True
            self.assertTrue(ex_row["minutes"][0]["available_inferred"])
            # #01: 自动导入 510300-20260112 三阶段现金分红事件且无未解释跳空
            self.assertEqual(snap["unsupported_actions"], [])
            self.assertEqual(by_day["2026-01-16"]["cash_events"][0]["stage"], "registered")
            self.assertEqual(by_day["2026-01-19"]["cash_events"][0]["stage"], "receivable")
            self.assertEqual(by_day["2026-01-27"]["cash_events"][0]["stage"], "paid")

    def test_quant_predictor_no_lookahead_and_backfill(self):
        klines = _synthetic_klines(count=180)
        eval_idx = 140
        pred_before = _predict_at_index(klines, eval_idx, 5)
        self.assertIsNotNone(pred_before)

        # 极端篡改 eval_idx 之后的未来行情，确认 eval_idx 处预测输出完全一致
        mutated = [dict(row) for row in klines]
        for idx in range(eval_idx + 1, len(mutated)):
            mutated[idx]["adjusted_close"] = 999.0
            mutated[idx]["close"] = 999.0
        pred_after = _predict_at_index(mutated, eval_idx, 5)
        self.assertEqual(pred_before["up_probability"], pred_after["up_probability"])
        self.assertEqual(pred_before["expected_return"], pred_after["expected_return"])

        # 验证滚动预测与到期自动回填
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "online.db")
            ledger.initialize()
            early_klines = klines[:160]
            forecast = predict_symbol("SH.510300", early_klines, horizon_days=5)
            self.assertIn(forecast["direction"], ("bullish", "neutral", "bearish"))
            self.assertEqual(len(forecast["factors"]), 8)
            self.assertIsNotNone(forecast["oos_accuracy"])

            fid = record_quant_forecast_if_needed(ledger, forecast)
            self.assertIsNotNone(fid)
            # 未满 5 天时不回填
            self.assertEqual(backfill_forecasts(ledger, "SH.510300", early_klines), 0)
            # 传入完整 180 天后，自动回填第 160 -> 165 天结果
            self.assertEqual(backfill_forecasts(ledger, "SH.510300", klines), 1)
            history = list_forecasts(ledger, symbol="SH.510300")
            self.assertEqual(history["stats"]["evaluated"], 1)
            self.assertIsNotNone(history["forecasts"][0]["target_day"])

    def test_deepseek_does_not_follow_redirects(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from etflab.deepseek_client import test_connection as check_connection

        seen = []

        class Target(BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append(self.headers.get("Authorization"))
                self.send_response(200); self.end_headers()

            def log_message(self, *args):
                pass

        class Redirector(BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(307)
                self.send_header("Location", f"http://127.0.0.1:{target.server_port}/x")
                self.end_headers()

            def log_message(self, *args):
                pass

        target, redirector = HTTPServer(("127.0.0.1", 0), Target), HTTPServer(("127.0.0.1", 0), Redirector)
        for server in (target, redirector):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with self.assertRaises(DeepSeekError):
                check_connection(api_key="secret-key", base_url=f"http://127.0.0.1:{redirector.server_port}/v1")
        finally:
            for server in (target, redirector):
                server.shutdown(); server.server_close()
        self.assertEqual(seen, [])

    def test_deepseek_rejects_remote_plain_http(self):
        from etflab.deepseek_client import test_connection as check_connection

        with patch("etflab.deepseek_client._open") as request:
            with self.assertRaisesRegex(DeepSeekError, "HTTPS"):
                check_connection(api_key="test-key", base_url="http://llm.example.com/v1")
            request.assert_not_called()

    def test_deepseek_connection_validates_address_and_requires_final_reply(self):
        from etflab.deepseek_client import test_connection as check_connection

        with patch("etflab.deepseek_client._open") as request:
            with self.assertRaisesRegex(DeepSeekError, "API Base URL"):
                check_connection(api_key="test-key", base_url="api.deepseek.com/v1")
            request.assert_not_called()

            response = request.return_value.__enter__.return_value
            response.read.return_value = json.dumps({
                "choices": [{"message": {"content": "", "reasoning_content": "partial"}}],
            }).encode()
            with self.assertRaisesRegex(DeepSeekError, "未返回最终答复"):
                check_connection(api_key="test-key", model="deepseek-reasoner")

            response.read.return_value = json.dumps({
                "choices": [{"message": {"content": '{"ok": true}'}}],
            }).encode()
            result = check_connection(
                api_key=" test-key ", base_url=" https://api.deepseek.com/v1/chat/completions ",
                model="deepseek-reasoner",
            )
            self.assertTrue(result["ok"])
            outgoing = request.call_args.args[0]
            self.assertEqual(outgoing.full_url, "https://api.deepseek.com/v1/chat/completions")
            self.assertEqual(outgoing.get_header("Authorization"), "Bearer test-key")

    def test_deepseek_client_and_market_ai_api_endpoints(self):
        with self.assertRaises(DeepSeekError):
            analyze_symbol(
                api_key="",
                symbol="SH.510300",
                quote={"price": 4.1},
                recent_klines=[],
                quant_forecast=None,
                positions=[],
            )

        with patch("etflab.deepseek_client._open", side_effect=HTTPError("https://api.deepseek.com", 401, "Unauthorized", {}, None)):
            with self.assertRaisesRegex(DeepSeekError, "401"):
                analyze_symbol(
                    api_key="sk-bad",
                    symbol="SH.510300",
                    quote={"price": 4.1},
                    recent_klines=[],
                    quant_forecast=None,
                    positions=[],
                )

        class FakeResp:
            def __init__(self, content_obj):
                self._raw = json.dumps({
                    "choices": [{
                        "message": {
                            "content": f"```json\n{json.dumps(content_obj, ensure_ascii=False)}\n```",
                            "reasoning_content": "先看均线再看量能。",
                        }
                    }]
                }).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        klines = _synthetic_klines(count=150)
        quote_map = {
            "SH.510300": {
                "symbol": "SH.510300", "name": "沪深300ETF", "code": "510300",
                "price": 4.123, "prev_close": 4.069, "open": 4.076,
                "volume_lots": 1000, "quote_time": "2026-12-10 12:05:48",
                "change": 0.054, "change_pct": 1.33, "high": 4.135, "low": 4.069,
                "amount_wan": 233766.0, "upper_limit": 4.476, "lower_limit": 3.662,
                "source": "测试公开行情",
            }
        }
        intraday_obj = {"symbol": "SH.510300", "date": "2026-12-10", "points": [{"time": "09:30", "price": 4.076, "volume_lots": 100, "cumulative_volume_lots": 100, "amount": 1000.0}]}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root / "online.db")
            ledger.initialize()
            app = create_api_app(root, token="test-secret-token-123456", bus=EventBus())

            with patch("etflab.api.fetch_realtime_quotes", return_value=quote_map), \
                 patch("etflab.api.fetch_intraday_minute", return_value=intraday_obj), \
                 patch("etflab.api.fetch_daily_klines", return_value=klines), \
                 patch("etflab.public_market.fetch_realtime_quotes", return_value=quote_map):

                # 默认自选初始化 + 实时行情
                st, wl = asyncio.run(api_request(app, "/api/v1/market/watchlist"))
                self.assertEqual(st, 200)
                self.assertEqual(len(wl["items"]), 6)

                # 添加并删除自定义自选
                st, added = asyncio.run(api_request(app, "/api/v1/market/watchlist", "POST", {"symbol": "510300"}))
                self.assertEqual(st, 200)
                self.assertEqual(added["item"]["symbol"], "SH.510300")

                # 单标的详情 + 定量 AI 预测
                st, det = asyncio.run(api_request(app, "/api/v1/market/detail/510300"))
                self.assertEqual(st, 200)
                self.assertIsNotNone(det["quant_forecast"])
                self.assertEqual(len(det["forecasts"]), 1)

                # DeepSeek 标的实时研判（校验响应且不落盘密钥）
                fake_llm = FakeResp({
                    "stance": "bullish",
                    "confidence": 72,
                    "headline": "趋势稳健偏强，关注量能持续性",
                    "technical_summary": "站稳均线上方。",
                    "quant_alignment": "定量模型给出偏多概率。",
                    "risks": ["短线冲高回落风险"],
                    "action_suggestion": "控制单笔仓位。",
                })
                secret_key = "sk-never-persist-secret-xyz"
                with patch("etflab.deepseek_client._open", return_value=fake_llm):
                    st, ai_res = asyncio.run(api_request(
                        app, "/api/v1/ai/analyze-symbol", "POST",
                        {"symbol": "SH.510300", "horizon_days": 5},
                        extra_headers={"X-LLM-API-Key": secret_key, "X-LLM-Model": "deepseek-reasoner"},
                    ))
                self.assertEqual(st, 200)
                self.assertEqual(ai_res["analysis"]["stance"], "bullish")
                self.assertEqual(ai_res["analysis"]["reasoning_summary"], "先看均线再看量能。")

                # 确保密钥绝未写入 SQLite ai_forecast
                rows = ledger.rows("SELECT summary, detail_json FROM ai_forecast")
                joined = json.dumps(rows, ensure_ascii=False)
                self.assertNotIn(secret_key, joined)

                # DeepSeek 回测诊断
                with ledger.transaction() as db:
                    db.execute("""
                        INSERT INTO study_job(snapshot,mode,strategy,first,last,capital,slippage,state,result)
                        VALUES('pub.json','daily','momentum','2026-01-01','2026-03-01',10000000,5,'done',?)
                    """, (json.dumps({"strategy": {"cumulative_return": 0.05}, "benchmark": {"cumulative_return": 0.03}}),))

                diag_resp = FakeResp({
                    "rating": "良好",
                    "summary": "跑赢基准 2 个百分点",
                    "strengths": ["回撤控制较好"],
                    "weaknesses": ["换手偏低"],
                    "cost_and_drawdown_analysis": "手续费可控",
                    "improvements": ["观察震荡市适应性"],
                })
                with patch("etflab.deepseek_client._open", return_value=diag_resp):
                    st, diag = asyncio.run(api_request(
                        app, "/api/v1/ai/diagnose-study/1", "POST", {},
                        extra_headers={"X-LLM-API-Key": secret_key},
                    ))
                self.assertEqual(st, 200)
                self.assertEqual(diag["diagnosis"]["rating"], "良好")

                # 查询预测列表
                st, f_res = asyncio.run(api_request(app, "/api/v1/ai/forecasts?symbol=SH.510300"))
                self.assertEqual(st, 200)
                self.assertEqual(f_res["stats"]["total"], 2)

                # #16: 空 JSON 诊断对象不得默认评级为“良好”
                empty_diag_resp = FakeResp({})
                with patch("etflab.deepseek_client._open", return_value=empty_diag_resp):
                    st, empty_diag = asyncio.run(api_request(
                        app, "/api/v1/ai/diagnose-study/1", "POST", {},
                        extra_headers={"X-LLM-API-Key": secret_key},
                    ))
                self.assertEqual(st, 200)
                self.assertEqual(empty_diag["diagnosis"]["rating"], "无法评级")

    def test_forecast_backfill_uses_adjusted_returns_and_intraday_updates_before_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "online.db")
            ledger.initialize()
            # #14: 除息样本原始收益为 -1.10%，复权收益为 +0.1316%，看涨预测应按复权收益判为命中
            klines = _synthetic_klines(count=130, start_day=date(2026, 1, 5))
            base_idx = 120
            target_idx = 125
            base_day = klines[base_idx]["day"]
            target_day = klines[target_idx]["day"]
            klines[base_idx]["close"] = 10.000
            klines[base_idx]["adjusted_close"] = 10.000
            klines[target_idx]["close"] = 9.890         # 原始 -1.10%
            klines[target_idx]["adjusted_close"] = 10.0132  # 复权 +0.132%

            forecast = {
                "symbol": "SH.510300",
                "base_day": base_day,
                "base_price": 10.000,
                "base_adjusted_price": 10.000,
                "horizon_days": 5,
                "direction": "bullish",
                "up_probability": 0.65,
                "expected_return": 0.01,
                "composite_score": 65,
                "oos_accuracy": 0.6,
                "factors": [],
                "summary": "测试复权口径",
            }
            base_dt_open = datetime.combine(date.fromisoformat(base_day), datetime.min.time(), SHANGHAI).replace(hour=10, minute=30)
            fid = record_quant_forecast_if_needed(ledger, forecast, now=base_dt_open)

            # #15: 盘中二次更新应刷新基价，而不是锁死首次盘中价
            forecast_updated = {**forecast, "base_price": 9.896, "base_adjusted_price": 9.896}
            fid2 = record_quant_forecast_if_needed(ledger, forecast_updated, now=base_dt_open + timedelta(minutes=15))
            self.assertEqual(fid, fid2)
            saved = ledger.rows("SELECT base_price, is_intraday FROM ai_forecast WHERE id=?", (fid,))[0]
            self.assertAlmostEqual(saved["base_price"], 9.896)
            self.assertEqual(saved["is_intraday"], 1)

            # 恢复 base_adjusted_price=10.000 后测试未收盘不结算，收盘后按复权口径命中
            with ledger.transaction() as db:
                db.execute("UPDATE ai_forecast SET base_adjusted_price=10.0 WHERE id=?", (fid,))
            target_d = date.fromisoformat(target_day)
            before_close = datetime.combine(target_d, datetime.min.time(), SHANGHAI).replace(hour=14, minute=30)
            after_close = datetime.combine(target_d, datetime.min.time(), SHANGHAI).replace(hour=15, minute=10)
            self.assertEqual(backfill_forecasts(ledger, "SH.510300", klines[:target_idx + 1], now=before_close), 0)
            self.assertEqual(backfill_forecasts(ledger, "SH.510300", klines[:target_idx + 1], now=after_close), 1)
            evaluated = ledger.rows("SELECT hit, actual_return FROM ai_forecast WHERE id=?", (fid,))[0]
            self.assertEqual(evaluated["hit"], 1)
            self.assertGreater(evaluated["actual_return"], 0)

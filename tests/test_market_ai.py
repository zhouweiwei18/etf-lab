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
            sina_5m = {
                sample_day: [
                    {
                        "day": f"{sample_day} 10:05:00",
                        "open": "4.000",
                        "high": "4.050",
                        "low": "3.990",
                        "close": "4.020",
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

        with patch("urllib.request.urlopen", side_effect=HTTPError("https://api.deepseek.com", 401, "Unauthorized", {}, None)):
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
                with patch("urllib.request.urlopen", return_value=fake_llm):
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
                with patch("urllib.request.urlopen", return_value=diag_resp):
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

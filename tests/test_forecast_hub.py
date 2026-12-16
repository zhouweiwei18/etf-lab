"""forecast_hub 数据源、跨时区对齐与无未来函数金丝雀测试。"""

from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from forecast_hub.evaluation import comparisons
from forecast_hub.market_data import (
    AssetSpec,
    align_context_index,
    load_watchlist_specs,
    parse_eastmoney_fund_js,
    parse_yahoo_chart_json,
    reconstruct_multiplicative_etf_adj,
)
from forecast_hub.predictor import build_feature_matrix, predict_at_index
from forecast_hub.tracker import (
    is_prediction_late,
    load_records,
    settle_records,
    update_and_export,
)


def _make_synthetic_series(n: int = 420, start_year: int = 2023) -> list[dict]:
    from datetime import date, timedelta
    rows = []
    d = date(start_year, 1, 2)
    price = 100.0
    i = 0
    while len(rows) < n:
        if d.weekday() < 5:
            # 构造非单调波动序列
            chg = 0.008 * ((i % 7) - 3) / 3.0 + (0.003 if (i % 11) < 6 else -0.003)
            price = round(price * (1.0 + chg), 4)
            rows.append({
                "day": d.isoformat(),
                "open": price,
                "close": price,
                "adjusted_close": price,
                "high": round(price * 1.01, 4),
                "low": round(price * 0.99, 4),
                "volume": 1_000_000.0 + (i % 9) * 100_000.0,
            })
            i += 1
        d += timedelta(days=1)
    return rows


class ForecastHubTests(unittest.TestCase):
    def test_cross_timezone_alignment_no_leakage(self):
        us_days = ["2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15"]
        cn_days = ["2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15"]
        # CN 标的在 2026-12-15 下午收盘，绝不能读到美股 2026-12-15（北京时间 12-16 凌晨收盘）
        self.assertEqual(align_context_index("CN", "2026-12-15", "US", us_days), 2)
        self.assertEqual(us_days[2], "2026-12-14")
        # US 标的在 2026-12-15 收盘，可以读到 CN 2026-12-15（早已收盘）与 US 2026-12-15
        self.assertEqual(align_context_index("US", "2026-12-15", "CN", cn_days), 3)
        self.assertEqual(align_context_index("US", "2026-12-15", "US", us_days), 3)

    def test_future_data_canary_invariance(self):
        """修改 eval_idx+1 之后的未来行情与同日美股数据，对 CN 标的在 eval_idx 的预测必须逐位一致。"""
        cn_spec = AssetSpec("CN.000300", "沪深300", "cn_index", "CN", "sh000300")
        rows = _make_synthetic_series(420)
        us_rows = _make_synthetic_series(420)
        vix_rows = [dict(r, close=20.0 + (i % 5), adjusted_close=20.0 + (i % 5)) for i, r in enumerate(us_rows)]

        ctx_a = {
            "CN.000300": rows,
            "CN.000001": rows,
            "CN.399006": rows,
            "US.SPX": us_rows,
            "MACRO.VIX": vix_rows,
            "MACRO.TNX": vix_rows,
            "MACRO.USDCNY": vix_rows,
        }
        eval_idx = 340
        eval_day = rows[eval_idx]["day"]

        # 构造篡改了 eval_idx 之后全部 CN 未来价格、以及 >= eval_day 的美股/VIX 的对照数据
        rows_b = [dict(r) for r in rows]
        for k in range(eval_idx + 1, len(rows_b)):
            rows_b[k]["close"] *= 3.5
            rows_b[k]["adjusted_close"] *= 3.5
            rows_b[k]["volume"] *= 9.0

        us_b = [dict(r) for r in us_rows]
        vix_b = [dict(r) for r in vix_rows]
        for r in us_b:
            if r["day"] >= eval_day:
                r["adjusted_close"] *= 2.0
        for r in vix_b:
            if r["day"] >= eval_day:
                r["adjusted_close"] = 80.0

        ctx_b = {
            "CN.000300": rows_b,
            "CN.000001": rows_b,
            "CN.399006": rows_b,
            "US.SPX": us_b,
            "MACRO.VIX": vix_b,
            "MACRO.TNX": vix_b,
            "MACRO.USDCNY": vix_b,
        }

        bundle_a = build_feature_matrix(cn_spec, rows, ctx_a)
        bundle_b = build_feature_matrix(cn_spec, rows_b, ctx_b)
        for h in (5, 10, 20):
            pred_a = predict_at_index(bundle_a, eval_idx, h)
            pred_b = predict_at_index(bundle_b, eval_idx, h)
            self.assertIsNotNone(pred_a)
            self.assertEqual(pred_a["up_probability"], pred_b["up_probability"])
            self.assertEqual(pred_a["expected_return"], pred_b["expected_return"])
            self.assertEqual(pred_a["conviction"], pred_b["conviction"])
            self.assertEqual(pred_a["tier"], pred_b["tier"])
            self.assertEqual(pred_a["experts"], pred_b["experts"])
            comp_a = comparisons(cn_spec, bundle_a, eval_idx, h, pred_a["up_probability"])
            comp_b = comparisons(cn_spec, bundle_b, eval_idx, h, pred_b["up_probability"])
            self.assertEqual(comp_a, comp_b)

    def test_eastmoney_fund_parser_timezone_and_adj_return(self):
        # 1797177600000 ms == 2026-12-14 00:00:00 +08:00 (UTC 是 2026-12-13 16:00:00!)
        # 1797264000000 ms == 2026-12-15 00:00:00 +08:00
        js = '''
        var fS_name = "测试精选混合";
        var Data_netWorthTrend = [
            {"x": 1797177600000, "y": 2.0000, "equityReturn": 0.50},
            {"x": 1797264000000, "y": 1.8000, "equityReturn": 10.00}
        ];
        '''
        now_utc = datetime(2026, 12, 16, 2, 0, tzinfo=ZoneInfo("UTC"))
        name, rows = parse_eastmoney_fund_js(js, now_utc=now_utc)
        self.assertEqual(name, "测试精选混合")
        self.assertEqual([r["day"] for r in rows], ["2026-12-14", "2026-12-15"])
        # 虽然第2天单位净值因分红除权从 2.0 降到 1.8，但复权增长率按 equityReturn=+10% 计算应为 2.2
        self.assertAlmostEqual(rows[1]["adjusted_close"], 2.2, places=5)
        self.assertIsNone(rows[1]["volume"])

    def test_etf_additive_to_multiplicative_reconstruction(self):
        # 模拟 3 天：Day1->Day2 无分红；Day2->Day3 派息 0.2 元（raw 1.0->0.8, 腾讯等差 qfq 0.8->0.8）
        raw_rows = [
            {"day": "2025-01-01", "open": 1.0, "close": 1.0, "adjusted_close": 0.8, "high": 1.0, "low": 1.0, "volume": 100},
            {"day": "2025-01-02", "open": 1.0, "close": 1.0, "adjusted_close": 0.8, "high": 1.0, "low": 1.0, "volume": 100},
            {"day": "2025-01-03", "open": 0.8, "close": 0.8, "adjusted_close": 0.8, "high": 0.8, "low": 0.8, "volume": 100},
        ]
        rec = reconstruct_multiplicative_etf_adj(raw_rows)
        # 真实全收益每天都是 0%（Day3 除息后 0.8 + 0.2 派息 = 1.0），所以三日等比复权收盘应全相等 == 0.8
        self.assertAlmostEqual(rec[0]["adjusted_close"], 0.8, places=5)
        self.assertAlmostEqual(rec[1]["adjusted_close"], 0.8, places=5)
        self.assertAlmostEqual(rec[2]["adjusted_close"], 0.8, places=5)

    def test_yahoo_chart_timezone_and_unclosed_filter(self):
        # 2026-12-15 14:30 America/New_York = 19:30 UTC (尚未收盘，应被过滤)
        # 2026-12-14 16:00 America/New_York = 21:00 UTC (已收盘，保留)
        ts_14 = int(datetime(2026, 12, 14, 16, 0, tzinfo=ZoneInfo("America/New_York")).timestamp())
        ts_15 = int(datetime(2026, 12, 15, 14, 30, tzinfo=ZoneInfo("America/New_York")).timestamp())
        payload = json.dumps({
            "chart": {
                "result": [{
                    "meta": {"exchangeTimezoneName": "America/New_York"},
                    "timestamp": [ts_14, ts_15],
                    "indicators": {
                        "quote": [{"open": [100, 101], "close": [101, 102], "high": [102, 103], "low": [99, 100], "volume": [10, 5]}],
                        "adjclose": [{"adjclose": [101, 102]}],
                    },
                }]
            }
        })
        now_ny = datetime(2026, 12, 15, 15, 0, tzinfo=ZoneInfo("America/New_York"))
        rows = parse_yahoo_chart_json(payload, now_utc=now_ny)
        self.assertEqual([r["day"] for r in rows], ["2026-12-14"])

    def test_yahoo_chart_recovers_closed_bar_from_meta_when_quote_close_null(self):
        ts_14 = int(datetime(2026, 12, 14, 9, 30, tzinfo=ZoneInfo("America/New_York")).timestamp())
        ts_15 = int(datetime(2026, 12, 15, 9, 30, tzinfo=ZoneInfo("America/New_York")).timestamp())
        reg_15 = int(datetime(2026, 12, 15, 17, 15, tzinfo=ZoneInfo("America/New_York")).timestamp())
        # (a) 2026-12-15 close=None 但已收盘且 meta.regularMarketTime 在当日收盘后
        payload_null = json.dumps({
            "chart": {
                "result": [{
                    "meta": {
                        "exchangeTimezoneName": "America/New_York",
                        "regularMarketTime": reg_15,
                        "regularMarketPrice": 25728.479,
                        "regularMarketDayHigh": 26245.02,
                        "regularMarketDayLow": 25725.86,
                        "regularMarketVolume": 1553178000,
                    },
                    "timestamp": [ts_14, ts_15],
                    "indicators": {
                        "quote": [{
                            "open": [26348.99, 26196.82],
                            "close": [25951.63, None],
                            "high": [26700.72, 26245.02],
                            "low": [25947.61, 25725.86],
                            "volume": [8671120000, 1553178000],
                        }],
                        "adjclose": [{"adjclose": [25951.63, None]}],
                    },
                }]
            }
        })
        after_close_ny = datetime(2026, 12, 16, 0, 30, tzinfo=ZoneInfo("America/New_York"))
        rows = parse_yahoo_chart_json(payload_null, now_utc=after_close_ny)
        self.assertEqual([r["day"] for r in rows], ["2026-12-14", "2026-12-15"])
        self.assertAlmostEqual(rows[-1]["close"], 25728.479, places=3)
        self.assertAlmostEqual(rows[-1]["open"], 26196.82, places=2)

        # (b) 若在美股未收盘时刻（如 14:30 ET），2026-12-15 仍必须被过滤
        before_close_ny = datetime(2026, 12, 15, 14, 30, tzinfo=ZoneInfo("America/New_York"))
        rows_unclosed = parse_yahoo_chart_json(payload_null, now_utc=before_close_ny)
        self.assertEqual([r["day"] for r in rows_unclosed], ["2026-12-14"])

        # (c) 若 Yahoo 彻底省略最后一个已收盘 timestamp，也可从 meta 补齐
        payload_omitted = json.dumps({
            "chart": {
                "result": [{
                    "meta": {
                        "exchangeTimezoneName": "America/New_York",
                        "regularMarketTime": reg_15,
                        "regularMarketPrice": 25728.479,
                        "regularMarketDayHigh": 26245.02,
                        "regularMarketDayLow": 25725.86,
                        "regularMarketVolume": 1553178000,
                    },
                    "timestamp": [ts_14],
                    "indicators": {
                        "quote": [{"open": [26348.99], "close": [25951.63], "high": [26700.72], "low": [25947.61], "volume": [8671120000]}],
                        "adjclose": [{"adjclose": [25951.63]}],
                    },
                }]
            }
        })
        rows_omitted = parse_yahoo_chart_json(payload_omitted, now_utc=after_close_ny)
        self.assertEqual([r["day"] for r in rows_omitted], ["2026-12-14", "2026-12-15"])
        self.assertAlmostEqual(rows_omitted[-1]["close"], 25728.479, places=3)

    def test_date_rollback_blocks_freeze_and_export(self):
        us_spec = AssetSpec("US.NDX", "纳斯达克100", "us_index", "US", "^NDX")
        rows = _make_synthetic_series(380)
        vix_rows = [dict(r, close=20.0, adjusted_close=20.0) for r in rows]
        data_rollback = {
            "US.NDX": rows[:-1],
            "US.SPX": rows[:-1],
            "CN.000001": rows[:-1],
            "CN.000300": rows[:-1],
            "CN.399006": rows[:-1],
            "MACRO.VIX": vix_rows[:-1],
            "MACRO.TNX": vix_rows[:-1],
            "MACRO.USDCNY": vix_rows[:-1],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            rec_path = tmp_dir / "forecasts.jsonl"
            seed = {
                "id": f"US.NDX:{rows[-1]['day']}:T5:quant:forecasthub-v1",
                "symbol": "US.NDX",
                "name": "纳斯达克100",
                "asset_type": "us_index",
                "market": "US",
                "base_day": rows[-1]["day"],
                "base_price": rows[-1]["close"],
                "base_adjusted_price": rows[-1]["adjusted_close"],
                "horizon": 5,
                "source": "quant",
                "model_version": "forecasthub-v1",
                "generated_at": "2024-06-20T06:30:00+08:00",
                "late": False,
                "up_probability": 0.55,
                "expected_return": 0.01,
                "target_ref_price": rows[-1]["close"] * 1.01,
                "direction": "bullish",
                "conviction": 0.1,
                "tier": "medium",
                "status": "pending",
                "target_day": None,
                "actual_price": None,
                "actual_return": None,
                "hit": None,
                "settled_at": None,
            }
            original_text = json.dumps(seed) + "\n"
            rec_path.write_text(original_text, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "回退"):
                update_and_export(
                    (us_spec,),
                    data_rollback,
                    records_path=rec_path,
                    audit_path=tmp_dir / "audit.json",
                    raw_backtest_path=tmp_dir / "missing.json",
                    site_dir=tmp_dir / "site",
                )
            self.assertEqual(rec_path.read_text(encoding="utf-8"), original_text)

    def test_watchlist_contains_eight_user_targets(self):
        specs = load_watchlist_specs()
        symbols = [s.symbol for s in specs]
        self.assertEqual(
            symbols,
            ["US.NDX", "US.SPX", "CN.000132", "CN.000300", "CN.399006", "CN.000688", "SH.518880", "FUND.000216"],
        )

    def test_tracker_idempotent_freeze_settle_and_late_flag(self):
        # 2026-12-15 收盘 CN 标的在 12-15 16:00 冻结不迟发；在 12-16 10:30 生成则标为迟发
        self.assertFalse(is_prediction_late("CN", "2026-12-15", datetime(2026, 12, 15, 8, 0, tzinfo=ZoneInfo("UTC"))))
        self.assertTrue(is_prediction_late("CN", "2026-12-15", datetime(2026, 12, 16, 2, 30, tzinfo=ZoneInfo("UTC"))))
        # US 标的 12-15 收盘，在北京时间 12-16 10:30 (美东 12-15 21:30) 仍早于 12-16 美东开盘，不迟发
        self.assertFalse(is_prediction_late("US", "2026-12-15", datetime(2026, 12, 16, 2, 30, tzinfo=ZoneInfo("UTC"))))

        cn_spec = AssetSpec("CN.000300", "沪深300", "cn_index", "CN", "sh000300")
        rows = _make_synthetic_series(420)
        vix_rows = [dict(r, close=20.0, adjusted_close=20.0) for r in rows]
        data = {
            "CN.000300": rows[:400],
            "CN.000001": rows[:400],
            "CN.399006": rows[:400],
            "US.SPX": rows[:400],
            "MACRO.VIX": vix_rows[:400],
            "MACRO.TNX": vix_rows[:400],
            "MACRO.USDCNY": vix_rows[:400],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            rec_path = tmp_dir / "forecasts.jsonl"
            aud_path = tmp_dir / "audit.json"
            raw_bt = tmp_dir / "missing_bt.json"
            site_dir = tmp_dir / "site"

            # 预置一条过去未结算的 T+5 记录，验证自动结算；并验证重复导出不覆盖原预测值
            base_idx = 380
            seed_rec = {
                "id": f"CN.000300:{rows[base_idx]['day']}:T5:quant:forecasthub-v1",
                "symbol": "CN.000300",
                "name": "沪深300",
                "asset_type": "cn_index",
                "market": "CN",
                "base_day": rows[base_idx]["day"],
                "base_price": rows[base_idx]["close"],
                "base_adjusted_price": rows[base_idx]["adjusted_close"],
                "horizon": 5,
                "source": "quant",
                "model_version": "forecasthub-v1",
                "generated_at": "2024-06-20T16:00:00+08:00",
                "late": False,
                "up_probability": 0.61,
                "expected_return": 0.02,
                "target_ref_price": rows[base_idx]["close"] * 1.02,
                "direction": "bullish",
                "conviction": 0.4,
                "tier": "high",
                "status": "pending",
                "target_day": None,
                "actual_price": None,
                "actual_return": None,
                "hit": None,
                "settled_at": None,
            }
            rec_path.write_text(json.dumps(seed_rec) + "\n", encoding="utf-8")

            bundle1 = update_and_export(
                (cn_spec,),
                data,
                records_path=rec_path,
                audit_path=aud_path,
                raw_backtest_path=raw_bt,
                site_dir=site_dir,
                now_utc=datetime(2024, 7, 20, 8, 0, tzinfo=ZoneInfo("UTC")),
            )
            self.assertEqual(bundle1["summary"]["newly_settled"], 1)
            self.assertEqual(bundle1["summary"]["new_frozen"], 3)
            self.assertTrue((site_dir / "dashboard_data.json").is_file())
            self.assertTrue((site_dir / "dashboard_data.js").is_file())

            # 同一天重复运行一次，不能重复冻结，且原已结算记录的预测值保持不变
            bundle2 = update_and_export(
                (cn_spec,),
                data,
                records_path=rec_path,
                audit_path=aud_path,
                raw_backtest_path=raw_bt,
                site_dir=site_dir,
                now_utc=datetime(2024, 7, 20, 9, 0, tzinfo=ZoneInfo("UTC")),
            )
            self.assertEqual(bundle2["summary"]["new_frozen"], 0)
            saved = load_records(rec_path)
            self.assertEqual(len(saved), 4)
            settled_seed = next(r for r in saved if r["id"] == seed_rec["id"])
            self.assertEqual(settled_seed["status"], "settled")
            self.assertEqual(settled_seed["target_day"], rows[base_idx + 5]["day"])
            self.assertEqual(settled_seed["up_probability"], 0.61)

    def test_backtest_evaluate_standalone_without_etflab(self):
        from forecast_hub.backtest import evaluate_symbol_horizon

        cn_spec = AssetSpec("CN.000300", "沪深300", "cn_index", "CN", "sh000300")
        rows = _make_synthetic_series(380)
        vix_rows = [dict(r, close=20.0, adjusted_close=20.0) for r in rows]
        data = {
            "CN.000300": rows,
            "CN.000001": rows,
            "CN.399006": rows,
            "US.SPX": rows,
            "MACRO.VIX": vix_rows,
            "MACRO.TNX": vix_rows,
            "MACRO.USDCNY": vix_rows,
        }
        res = evaluate_symbol_horizon(cn_spec, data, 10, step=10)
        self.assertGreater(res["eval_count"], 0)
        self.assertIn("Legacy-8Factor", res["models"])
        self.assertIn("ForecastHub-HighConviction", res["models"])


if __name__ == "__main__":
    unittest.main()

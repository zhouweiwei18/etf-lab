"""v2 校准方向与 volrisk-v1 波动风险预警：防未来函数、台账不可篡改与并行幂等测试。"""

from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from test_forecast_hub import _make_synthetic_series
from forecast_hub.market_data import AssetSpec, DEFAULT_MACRO_SPECS
from forecast_hub.tracker import load_records, update_and_export
from forecast_hub.v2 import (
    V2_MODEL_VERSION,
    VOL_RISK_VERSION,
    load_vol_risk_records,
    make_v2_direction,
    predict_vol_risk_series,
    save_vol_risk_records,
    settle_vol_risk_records,
)


class V2VolRiskTests(unittest.TestCase):
    def test_macro_specs_include_hyg_ief_vix3m(self):
        syms = {s.symbol for s in DEFAULT_MACRO_SPECS}
        self.assertTrue({"MACRO.HYG", "MACRO.IEF", "MACRO.VIX3M"} <= syms)

    def test_vol_risk_future_data_canary_invariance(self):
        cn_spec = AssetSpec("CN.000300", "沪深300", "cn_index", "CN", "sh000300")
        rows = _make_synthetic_series(420)
        us_rows = _make_synthetic_series(420)
        vix_rows = [dict(r, close=20.0 + (i % 6), adjusted_close=20.0 + (i % 6)) for i, r in enumerate(us_rows)]
        v3m_rows = [dict(r, close=22.0 + (i % 4), adjusted_close=22.0 + (i % 4)) for i, r in enumerate(us_rows)]
        hyg_rows = [dict(r, close=75.0 + 0.1 * (i % 5), adjusted_close=75.0 + 0.1 * (i % 5)) for i, r in enumerate(us_rows)]
        ief_rows = [dict(r, close=92.0 - 0.05 * (i % 4), adjusted_close=92.0 - 0.05 * (i % 4)) for i, r in enumerate(us_rows)]

        ctx_a = {
            "CN.000300": rows,
            "MACRO.VIX": vix_rows,
            "MACRO.VIX3M": v3m_rows,
            "MACRO.HYG": hyg_rows,
            "MACRO.IEF": ief_rows,
        }
        eval_idx = 340
        eval_day = rows[eval_idx]["day"]

        rows_b = [dict(r) for r in rows]
        for k in range(eval_idx + 1, len(rows_b)):
            rows_b[k]["close"] *= 3.0
            rows_b[k]["adjusted_close"] *= 3.0

        def mutate_us(series, mult):
            out = [dict(r) for r in series]
            for r in out:
                if r["day"] >= eval_day:
                    r["close"] *= mult
                    r["adjusted_close"] *= mult
            return out

        ctx_b = {
            "CN.000300": rows_b,
            "MACRO.VIX": mutate_us(vix_rows, 3.0),
            "MACRO.VIX3M": mutate_us(v3m_rows, 0.5),
            "MACRO.HYG": mutate_us(hyg_rows, 2.0),
            "MACRO.IEF": mutate_us(ief_rows, 0.7),
        }

        for h in (10, 20):
            pa = predict_vol_risk_series(cn_spec, rows, ctx_a, h, [eval_idx])[0]
            pb = predict_vol_risk_series(cn_spec, rows_b, ctx_b, h, [eval_idx])[0]
            self.assertEqual(pa["high_vol_prob"], pb["high_vol_prob"])
            self.assertEqual(pa["risk_level"], pb["risk_level"])
            self.assertEqual(pa["baseline_median_vol"], pb["baseline_median_vol"])
            self.assertEqual(pa["current_vol_20"], pb["current_vol_20"])

    def test_v2_direction_abstain_and_calibration(self):
        us_spec = AssetSpec("US.NDX", "纳斯达克100", "us_index", "US", "^NDX")
        kc_spec = AssetSpec("CN.000688", "科创50", "cn_index", "CN", "sh000688")
        hs_spec = AssetSpec("CN.000300", "沪深300", "cn_index", "CN", "sh000300")
        gold_spec = AssetSpec("SH.518880", "华安黄金ETF", "cn_etf", "CN", "sh518880", ext_lead_symbol="MACRO.GOLD")

        v1_pred = {
            "up_probability": 0.78,
            "expected_return": 0.04,
            "has_conflict": False,
            "comparisons": {"frequency": 0.52},
        }
        for sp in (us_spec, kc_spec):
            out = make_v2_direction(sp, v1_pred, 10)
            self.assertEqual(out["tier"], "abstain")
            self.assertEqual(out["signal_mode"], "abstain_no_edge")
            self.assertEqual(out["conviction"], 0.0)
            self.assertAlmostEqual(out["up_probability"], 0.52)

        hs_out = make_v2_direction(hs_spec, v1_pred, 10)
        # 0.52 + 0.25 * (0.78 - 0.52) = 0.585 -> dev 0.085 >= 0.06 -> high
        self.assertAlmostEqual(hs_out["up_probability"], 0.585, places=6)
        self.assertEqual(hs_out["tier"], "high")
        self.assertEqual(hs_out["direction"], "bullish")
        self.assertEqual(hs_out["shrink_k"], 0.25)

        gold_out = make_v2_direction(gold_spec, v1_pred, 20)
        # 0.52 + 0.50 * (0.78 - 0.52) = 0.65 -> high
        self.assertAlmostEqual(gold_out["up_probability"], 0.65, places=6)
        self.assertEqual(gold_out["shrink_k"], 0.50)

    def test_vol_risk_ledger_immutability_and_settlement(self):
        rows = _make_synthetic_series(380)
        data = {"CN.000300": rows}
        pending = {
            "id": f"CN.000300:{rows[300]['day']}:T10:volrisk:{VOL_RISK_VERSION}",
            "symbol": "CN.000300",
            "name": "沪深300",
            "asset_type": "cn_index",
            "market": "CN",
            "base_day": rows[300]["day"],
            "horizon": 10,
            "source": "volrisk",
            "model_version": VOL_RISK_VERSION,
            "generated_at": "2024-06-20T16:00:00+08:00",
            "late": False,
            "high_vol_prob": 0.68,
            "base_rate": 0.48,
            "risk_level": "high",
            "current_vol_20": 0.18,
            "baseline_median_vol": 0.01,
            "status": "pending",
            "target_day": None,
            "actual_vol": None,
            "actual_high_vol": None,
            "actual_return": None,
            "hit": None,
            "settled_at": None,
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vol_risk.jsonl"
            save_vol_risk_records([pending], path)
            for bad in ([], [pending, pending], [dict(pending, high_vol_prob=0.2)]):
                with self.assertRaises(ValueError):
                    save_vol_risk_records(bad, path)
            self.assertEqual(settle_vol_risk_records([pending], data), 1)
            self.assertEqual(pending["status"], "settled")
            self.assertEqual(pending["target_day"], rows[310]["day"])
            self.assertEqual(pending["actual_high_vol"], 1)
            self.assertEqual(pending["hit"], 1)
            save_vol_risk_records([pending], path)
            with self.assertRaises(ValueError):
                save_vol_risk_records([dict(pending, hit=0)], path)

    def test_parallel_v2_and_vol_risk_export_idempotent(self):
        cn_spec = AssetSpec("CN.000300", "沪深300", "cn_index", "CN", "sh000300")
        rows = _make_synthetic_series(420)
        vix_rows = [dict(r, close=20.0 + (i % 5), adjusted_close=20.0 + (i % 5)) for i, r in enumerate(rows)]
        data = {
            "CN.000300": rows[:400],
            "CN.000001": rows[:400],
            "CN.399006": rows[:400],
            "US.SPX": rows[:400],
            "MACRO.VIX": vix_rows[:400],
            "MACRO.VIX3M": vix_rows[:400],
            "MACRO.HYG": rows[:400],
            "MACRO.IEF": rows[:400],
            "MACRO.TNX": vix_rows[:400],
            "MACRO.USDCNY": vix_rows[:400],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            rec_path = tmp_dir / "forecasts.jsonl"
            v2_path = tmp_dir / "forecasts_v2.jsonl"
            vol_path = tmp_dir / "vol_risk.jsonl"
            aud_path = tmp_dir / "audit.json"
            vol_aud_path = tmp_dir / "vol_risk_audit.json"
            site_dir = tmp_dir / "site"

            b1 = update_and_export(
                (cn_spec,),
                data,
                records_path=rec_path,
                v2_records_path=v2_path,
                vol_risk_records_path=vol_path,
                audit_path=aud_path,
                vol_risk_audit_path=vol_aud_path,
                raw_backtest_path=tmp_dir / "missing.json",
                site_dir=site_dir,
                now_utc=datetime(2024, 7, 20, 8, 0, tzinfo=ZoneInfo("UTC")),
            )
            self.assertEqual(b1["summary"]["new_frozen"], 3)
            self.assertEqual(b1["summary"]["v2_live"]["new_frozen"], 3)
            self.assertEqual(b1["summary"]["vol_risk_summary"]["new_frozen"], 2)
            self.assertEqual(len(load_records(rec_path)), 3)
            self.assertEqual(len(load_records(v2_path)), 3)
            self.assertEqual(len(load_vol_risk_records(vol_path)), 2)
            self.assertTrue(all(r["model_version"] == V2_MODEL_VERSION for r in load_records(v2_path)))

            b2 = update_and_export(
                (cn_spec,),
                data,
                records_path=rec_path,
                v2_records_path=v2_path,
                vol_risk_records_path=vol_path,
                audit_path=aud_path,
                vol_risk_audit_path=vol_aud_path,
                raw_backtest_path=tmp_dir / "missing.json",
                site_dir=site_dir,
                now_utc=datetime(2024, 7, 20, 9, 0, tzinfo=ZoneInfo("UTC")),
            )
            self.assertEqual(b2["summary"]["new_frozen"], 0)
            self.assertEqual(b2["summary"]["v2_live"]["new_frozen"], 0)
            self.assertEqual(b2["summary"]["vol_risk_summary"]["new_frozen"], 0)


if __name__ == "__main__":
    unittest.main()

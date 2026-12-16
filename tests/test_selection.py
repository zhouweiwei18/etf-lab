"""年度选模的时间隔离、同日对照和发布保护。"""
from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from test_forecast_hub import _make_synthetic_series
from forecast_hub.annual import annual_plans
from forecast_hub.evaluation import MODEL_VERSION, comparisons
from forecast_hub.market_data import load_watchlist_specs
from forecast_hub.predictor import build_feature_matrix, predict_at_index
from forecast_hub.regime import HORIZON, REGIME
from forecast_hub.selection import (SELECTOR, candidates, choose, combine, fixed_holdout,
                                    shadow, train_task, walk_forward)


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.spec = load_watchlist_specs()[4]
        self.names = candidates(self.spec)

    def samples(self, year, best):
        start = date(year, 1, 1)
        rows = []
        for i in range(150):
            y = i % 2
            p = {k: float(y if k == best else 1 - y) for k in self.names}
            rows.append(dict(day=str(start + timedelta(days=i)), target=str(start + timedelta(days=i + 5)),
                             y=y, p=dict(p, **{"frequency": 0.5, "always-up": 1.}), tier="high"))
        return rows

    def test_purge_and_freeze(self):
        valid = self.samples(2022, HORIZON)
        overlap = dict(valid[0], day="2022-12-30", target="2023-01-03")
        test = self.samples(2023, MODEL_VERSION)
        rows = valid + [overlap] + test
        plan, paired = walk_forward(self.spec, rows, 2024)
        fold = plan["folds"][0]
        self.assertEqual(fold["validation"]["n"], 150)
        self.assertLess(fold["validation"]["last_target"], fold["first"])
        self.assertEqual(fold["validation"]["model"], HORIZON)
        self.assertAlmostEqual(fold["validation"]["weights"][HORIZON], 1.0)
        self.assertEqual(fold["test"][SELECTOR]["accuracy"], 0)
        self.assertEqual(len(paired), len(test))
        self.assertFalse(plan["eligible"])
        self.assertEqual(choose(rows, self.names, 2023), choose(valid, self.names, 2023))

    def test_ties_and_small_samples_fall_back(self):
        rows = self.samples(2022, REGIME)
        small = choose(rows[:119], self.names, 2023)
        self.assertFalse(small["ready"])
        self.assertEqual(small["model"], MODEL_VERSION)
        self.assertEqual(small["weights"][MODEL_VERSION], 1.0)
        for row in rows:
            for k in self.names:
                row["p"][k] = row["p"][REGIME]
        tied = choose(rows, self.names, 2023)
        self.assertEqual(tied["model"], MODEL_VERSION)
        self.assertEqual(tied["weights"][MODEL_VERSION], 1.0)

    def test_fixed_label_cutoff(self):
        rows = _make_synthetic_series(600)
        bundle = build_feature_matrix(self.spec, rows, {})
        def run():
            p = predict_at_index(bundle, 580, 10, fit_through=400)
            return p, comparisons(self.spec, bundle, 580, 10, p["up_probability"], fit_through=400)
        expected = run()
        # 保持查询日的 20 日动量、均线等特征不变，扰动其前的潜在训练标签。
        unrestricted = predict_at_index(bundle, 580, 10)
        bundle["closes"][401:560] *= 3
        self.assertNotEqual(unrestricted, predict_at_index(bundle, 580, 10))
        self.assertEqual(expected, run())

    def test_no_application_year_or_holdout_outcomes_used_to_choose(self):
        rows = _make_synthetic_series(1120, 2022)
        data = {self.spec.symbol: rows}
        fixed = fixed_holdout(self.spec, data, 20, 2026)
        self.assertLess(fixed["train_end"], "2024-01-01")
        self.assertLess(fixed["validation"]["last_target"], fixed["first"])
        for r in rows:
            if r["day"] >= "2025":
                r["adjusted_close"] *= 1.4
        self.assertEqual(fixed["validation"], fixed_holdout(self.spec, data, 20, 2026)["validation"])
        early = train_task(self.spec, data, 10, 2025)
        self.assertEqual(early, train_task(self.spec, {self.spec.symbol: [r for r in rows if r["day"] < "2025"]}, 10, 2025))

    def test_shadow_requires_gate_version_year(self):
        choice = dict(eligible=True, year=2026, version=SELECTOR, model=HORIZON,
                      weights={MODEL_VERSION: 0.25, HORIZON: 0.75})
        pred = dict(day="2026-03-02", up_probability=.60, comparisons={HORIZON: .40})
        self.assertAlmostEqual(shadow(choice, pred)[SELECTOR], 0.45)
        self.assertAlmostEqual(combine({MODEL_VERSION: .60, HORIZON: .40}, {MODEL_VERSION: 0.0}), 0.60)
        for change in ({"eligible": False}, {"version": "unknown"}, {"year": 2025}):
            self.assertEqual(shadow(choice | change, pred), {})
        self.assertEqual(pred["up_probability"], .60)

    def test_annual_lock_rollover_and_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plans.json"
            rows = _make_synthetic_series(350, 2023)
            data = {self.spec.symbol: rows}
            old = annual_plans([self.spec], data, path)
            self.assertEqual(set(old[self.spec.symbol]), {"5", "10", "20"})
            rows[0]["adjusted_close"] *= 2
            self.assertEqual(old, annual_plans([self.spec], data, path))
            rows.append(dict(rows[-1], day="2025-01-02"))
            annual_plans([self.spec], data, path)
            archive = json.loads(path.read_text())
            self.assertEqual(len(archive), 2)
            archive[f"{self.spec.symbol}:2025"]["tasks"]["5"]["eligible"] = True
            path.write_text(json.dumps(archive))
            with self.assertRaises(ValueError):
                annual_plans([self.spec], data, path)

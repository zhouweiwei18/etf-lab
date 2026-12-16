from datetime import date, datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_forecast_hub import _make_synthetic_series
from forecast_hub.audit import compatible, manifest
from forecast_hub.backtest import evaluate_symbol_horizon
from forecast_hub.evaluation import MODEL_VERSION, evaluate, live_review, nonoverlap, score
from forecast_hub.market_data import SHANGHAI, load_watchlist_specs
from forecast_hub.predictor import predict_series
from forecast_hub.tracker import (compute_recent_and_latest, maybe_run_llm_forecast,
                                  save_records, settle_records, update_and_export)


def record(i, p=.8):
    start = date(2024, 1, 1) + timedelta(days=7*i)
    return dict(id=str(i), base_day=start.isoformat(), target_day=(start+timedelta(days=7)).isoformat(),
                symbol="CN.399006", source="quant", model_version=MODEL_VERSION, horizon=5, status="settled",
                late=False, actual_return=.01, tier="high", up_probability=p, comparisons={"frequency": .6})


class TrustTests(unittest.TestCase):
    def setUp(self):
        self.spec = load_watchlist_specs()[4]
        self.rows = _make_synthetic_series(580)
        self.data = {self.spec.symbol: self.rows, "US.SPX": self.rows}

    def test_daily_replay_prefix_and_sampling(self):
        day = 549
        past = {k: v[:day+1] for k, v in self.data.items()}
        latest = compute_recent_and_latest(self.spec, past)
        for row in self.rows[day+1:]:
            row["adjusted_close"] *= 5
            row["volume"] = 0
        for h in (5, 10, 20):
            pred = predict_series(self.spec, self.rows, self.data, h, [310, 400, day, 560])[2]
            self.assertEqual({k: pred[k] for k in latest[h]["latest"]}, latest[h]["latest"])
        backtest = evaluate_symbol_horizon(self.spec, self.data, 10, step=3)
        sample = next(r for r in backtest["daily"] if r["day"] == self.rows[day]["day"])
        self.assertEqual(sample["p"][MODEL_VERSION], latest[10]["latest"]["up_probability"])

    def test_high_comparison_paired_dates_only(self):
        rows = [dict(day=str(i), target=str(i+1), p={MODEL_VERSION: .7, "frequency": .6, "always-up": 1.},
                     y=i%2, tier="high" if i%2 else "abstain") for i in range(6)]
        res = evaluate(rows)
        self.assertEqual(res["always-up"]["accuracy"], .5)
        self.assertEqual(res["always-up"]["high_accuracy"], 1)
        self.assertLess(res[MODEL_VERSION]["bss"], 0)
        self.assertIsNone(score([dict(y=1, p={MODEL_VERSION:.7, "frequency":1})])["bss"])

    def test_trend_and_controls(self):
        rows = [record(i, .65 if i < 20 else .8) for i in range(40)]
        self.assertEqual(live_review(rows[:-1], 5)["trend"], "样本不足")
        self.assertEqual(live_review(rows, 5)["trend"], "近期改善")
        self.assertEqual(live_review([record(i,.4) for i in range(40)], 5)["trend"], "近期未胜基准")
        self.assertEqual(live_review([record(i,.9 if i < 20 else .7) for i in range(40)],5)["trend"], "近期退化")
        self.assertEqual(len(nonoverlap([dict(day="01",target="06"),dict(day="05",target="07"),
                                         dict(day="06",target="11")])), 2)

    def test_separate_late_versions_and_ai(self):
        rows = [record(0), dict(record(1), late=True), dict(record(2), model_version="v2"),
                dict(record(3), horizon=10), dict(record(4), comparisons={}),
                dict(record(0), source="llm", model_version="A", up_probability=.7),
                dict(record(1), source="llm", model_version="A"),
                dict(record(0), source="llm", model_version="B", actual_return=-.01)]
        review = live_review(rows, 5)
        self.assertEqual(review["ranking"][MODEL_VERSION]["n"], 1)
        self.assertEqual(list(review["ai"]), ["A"])
        self.assertAlmostEqual(review["ai"]["A"]["blend"]["brier"], .0625)

    def test_ledger_immutable_and_adjustments(self):
        pending = dict(record(0), status="pending", base_day=self.rows[0]["day"], base_adjusted_price=999,
                       target_day=None, actual_return=None, direction="bullish")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "records.jsonl"
            save_records([pending], path)
            for changed in ([], [pending, pending], [dict(pending, up_probability=.1)]):
                with self.assertRaises(ValueError):
                    save_records(changed, path)
            self.assertEqual(settle_records([pending], self.data), 1)
            self.assertAlmostEqual(pending["actual_return"], self.rows[5]["adjusted_close"]/self.rows[0]["adjusted_close"]-1)
            save_records([pending], path)
            with self.assertRaises(ValueError):
                save_records([dict(pending, hit=2)], path)

    def test_audit_invalidation(self):
        meta = manifest([self.spec], self.data)
        self.assertTrue(compatible(meta, [self.spec], self.data))
        self.assertFalse(compatible(meta, [], self.data))
        self.rows[0]["adjusted_close"] += 1
        self.assertFalse(compatible(meta, [self.spec], self.data))

    @patch.dict("os.environ", {"FORECAST_LLM_API_KEY": "test"})
    @patch("urllib.request.urlopen")
    def test_ai_external_response(self, request):
        nodes = [dict(days=5, change=-.01, confidence=70),dict(days=10,change=.01,confidence=140)]
        response = {"choices":[{"message":{"content":json.dumps({"nodes":nodes})}}]}
        request.return_value.__enter__.return_value.read.return_value = json.dumps(response).encode()
        now = datetime.now(SHANGHAI)
        result = maybe_run_llm_forecast(self.spec, self.data, {}, now_utc=now)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["up_probability"], .3)
        request.side_effect = TimeoutError()
        self.assertEqual(maybe_run_llm_forecast(self.spec, self.data, {}, now_utc=now), [])

    def test_duplicate_market_days_block_export(self):
        self.rows.append(self.rows[-1])
        with self.assertRaisesRegex(ValueError, "行情"):
            update_and_export((self.spec,), self.data)

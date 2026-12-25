"""外部行情用固定响应，保留真实解析、校验、交易日判断和故障隔离。"""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from forecast_hub import live
from forecast_hub.market_data import ALL_DEFAULT_SPECS, NEW_YORK, SHANGHAI, MarketDataError
from forecast_hub.sessions import expected_day
from forecast_hub.tracker import is_prediction_late


NDX = ALL_DEFAULT_SPECS["US.NDX"]
NOW = datetime(2026, 12, 24, 13, 10, tzinfo=NEW_YORK)


def payload(hour=13):
    stamp = datetime(2026, 12, 24, hour, 0, tzinfo=NEW_YORK)
    prev = datetime(2026, 12, 23, 16, tzinfo=NEW_YORK)
    return json.dumps({"chart": {"result": [{
        "meta": {"regularMarketTime": stamp.timestamp(), "regularMarketPrice": 125},
        "timestamp": [prev.timestamp(), stamp.timestamp()],
        "indicators": {"quote": [{"close": [120, 124]}]},
    }]}})


class LiveTests(unittest.TestCase):
    def test_market_holidays_and_open_boundary(self):
        for market, base, opening, tz in (
            ("US", "2026-12-24", (2026, 12, 28), NEW_YORK),
            ("US", "2026-12-31", (2027, 1, 4), NEW_YORK),
            ("CN", "2027-02-04", (2027, 2, 15), SHANGHAI),
            ("CN", "2026-09-30", (2026, 10, 8), SHANGHAI),
        ):
            self.assertFalse(is_prediction_late(market, base, datetime(*opening, 9, 29, tzinfo=tz)))
            self.assertTrue(is_prediction_late(market, base, datetime(*opening, 9, 30, tzinfo=tz)))

    def test_expected_close_and_fund_publication(self):
        self.assertEqual(expected_day(NDX, NOW.replace(day=25)), "2026-12-24")
        self.assertEqual(expected_day(NDX, NOW.replace(day=23)), "2026-12-22")
        self.assertEqual(expected_day(NDX, NOW.replace(month=11, day=27)), "2026-11-27")
        cn = datetime(2026, 12, 24, 16, tzinfo=SHANGHAI)
        self.assertEqual(expected_day(ALL_DEFAULT_SPECS["CN.000300"], cn), "2026-12-24")
        fund = ALL_DEFAULT_SPECS["FUND.000216"]
        self.assertEqual(expected_day(fund, cn), "2026-12-23")
        self.assertEqual(expected_day(fund, cn.replace(hour=22, minute=30)), "2026-12-24")

    def test_early_close_never_accepts_intraday_or_future_snapshot(self):
        for hour in (12, 13, 14):
            with patch.object(live.market, "_http_get", return_value=payload(hour)):
                before = live.yahoo_rows(NDX, NOW.replace(minute=9), "query1")
                after = live.yahoo_rows(NDX, NOW, "query1")
                self.assertEqual(before[-1]["day"], "2026-12-23")
                self.assertEqual(after[-1]["close"], 125 if hour == 13 else 120)

    def test_retry_then_reject_regression_without_cache_overwrite(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with patch.object(live.market, "_http_get", side_effect=[payload(12), payload()]) as get:
                rows = live.refresh_one(NDX, NOW, "2026-12-23", folder)
                self.assertEqual(rows[-1]["day"], "2026-12-24")
                self.assertIn("query2.finance.yahoo.com", get.call_args.args[0])
            saved = folder / "US.NDX.json"
            previous = saved.read_bytes()
            with patch.object(live.market, "_http_get", return_value=payload(12)):
                with self.assertRaisesRegex(MarketDataError, "回退"):
                    live.refresh_one(NDX, NOW.replace(minute=9), "2026-12-24", folder)
            self.assertEqual(saved.read_bytes(), previous)

    def test_dependency_isolation(self):
        for failed, expected in (("US.NDX", 7), ("US.SPX", 3), ("MACRO.GOLD", 6),
                                 ("CN.000300", 2), ("MACRO.VIX", 0)):
            def fetch(spec, now, floor, cache_dir):
                if spec.symbol == failed:
                    raise MarketDataError(failed)
                return [{"day": "2026-12-24"}]

            with self.subTest(failed=failed), patch.object(live, "refresh_one", fetch):
                if not expected:
                    with self.assertRaisesRegex(MarketDataError, "所有标的"):
                        live.refresh_live(NOW)
                    continue
                targets, data, partial = live.refresh_live(NOW)
                self.assertTrue(partial)
                self.assertEqual(len(targets), expected)
                self.assertNotIn(failed, data)
                self.assertTrue(all(failed not in live.dependencies(s) for s in targets))

    def test_reject_holiday_and_truncated_series(self):
        with TemporaryDirectory() as tmp:
            for day, reason in (("2026-12-25", "休市日"), ("2026-12-24", "截断")):
                rows = [{"day": day, "close": 1, "adjusted_close": 1}]
                with patch.object(live, "yahoo_rows", return_value=rows):
                    with self.assertRaisesRegex(MarketDataError, reason):
                        live.refresh_one(NDX, NOW.replace(day=25), "2026-12-23", Path(tmp))
                self.assertFalse(list(Path(tmp).iterdir()))

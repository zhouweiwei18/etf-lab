import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from etflab.snapshot import freeze


class SnapshotTest(unittest.TestCase):
    def test_freeze_excludes_data_unavailable_at_cutoff_and_never_overwrites(self):
        symbol = "SH.510300"
        day = date(2026, 12, 10)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = {"calendar": [str(day)], "calendar_source": "日历源",
                       "source": "行情源", "listed": {symbol: "2012-05-28"},
                       "unsupported_actions": ["2015-01-01"], "rules": {symbol: []},
                       "days": {str(day): {"equity_verified": True, "daily": {symbol: {
                           "close": "10", "adjusted": "9", "available": "2026-12-10T16:00:00+08:00",
                           "verified": True,
                       }}}}}
            feed = root / "online-feed.json"
            feed.write_text(json.dumps(fixture))
            early = datetime.fromisoformat("2026-12-10T15:30:00+08:00")
            late = datetime.fromisoformat("2026-12-10T16:10:00+08:00")
            prior_path = root / "prior.json"
            prior = freeze(root, prior_path, day, day, early)
            self.assertFalse(prior["sessions"][0]["verified"])
            self.assertNotIn(symbol, prior["sessions"][0]["market"])
            current = freeze(root, root / "next.json", day, day, late)
            self.assertTrue(current["sessions"][0]["verified"])
            self.assertEqual(current["sessions"][0]["market"][symbol]["adjusted"], "9")
            self.assertEqual(current["unsupported_actions"], [])
            feed_day = fixture["days"][str(day)]
            feed_day["references"] = {symbol: {
                "available": "2026-12-10T09:25:00+08:00", "active": True, "verified": True,
                "source": "测试参考价", "reference": "10", "lower": "9", "upper": "11",
            }}
            opening = {"available": "2026-12-10T15:00:00+08:00", "active": False,
                       "source": "测试开盘", "verified": True, "price": "10"}
            feed_day["open"] = {symbol: opening}
            feed.write_text(json.dumps(fixture))
            delayed = freeze(root, root / "delayed.json", day, day, late)["sessions"][0]["market"][symbol]
            self.assertNotIn("open_verified", delayed)
            self.assertTrue(delayed["tradable"])
            opening["available"] = "2026-12-10T09:30:00+08:00"
            feed.write_text(json.dumps(fixture))
            timely = freeze(root, root / "timely.json", day, day, late)["sessions"][0]["market"][symbol]
            self.assertEqual(timely["open_available"], opening["available"])
            self.assertTrue(timely["open_verified"])
            self.assertFalse(timely["open_tradable"])
            with self.assertRaises(FileExistsError):
                freeze(root, prior_path, day, day, late)
            self.assertEqual(json.loads(prior_path.read_text()), prior)

    def test_freeze_rejects_bar_with_mismatched_reference_limits(self):
        symbol = "SH.510300"
        day = date(2026, 12, 10)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = {
                "calendar": [str(day)], "calendar_source": "日历源",
                "source": "行情源", "listed": {symbol: "2012-05-28"},
                "unsupported_actions": [], "rules": {symbol: []},
                "days": {str(day): {
                    "equity_verified": True,
                    "daily": {symbol: {"close": "10", "adjusted": "10", "available": "2026-12-10T16:00:00+08:00", "verified": True}},
                    "references": {symbol: {
                        "available": "2026-12-10T09:25:00+08:00", "active": True, "verified": True,
                        "source": "参考源", "reference": "10", "lower": "9", "upper": "11",
                    }},
                    "minutes": [{
                        "security": symbol, "source": "行情源",
                        "start": "2026-12-10T10:00:00+08:00", "end": "2026-12-10T10:05:00+08:00",
                        "received": "2026-12-10T10:05:02+08:00", "available": "2026-12-10T10:05:05+08:00",
                        "low": "9.95", "high": "10.05", "close": "10.00", "volume": 10000,
                        "lower": "9", "upper": "12",
                        "revision": "bad-limit", "status_known": True, "halted": False, "complete": True,
                        "retention_confirmed": True, "units_confirmed": True,
                        "time_confirmed": True, "interval_confirmed": True, "inferred": False,
                    }],
                }},
            }
            (root / "online-feed.json").write_text(json.dumps(fixture))
            frozen = freeze(root, root / "frozen.json", day, day, datetime.fromisoformat("2026-12-10T16:10:00+08:00"))
            self.assertNotIn("minutes", frozen["sessions"][0]["market"][symbol])

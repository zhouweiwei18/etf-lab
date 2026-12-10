import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

from etflab.domain import SHANGHAI
from etflab.market import MarketStore, Quote


class MarketTest(unittest.TestCase):
    def test_versions_are_immutable_and_quarantined(self):
        with tempfile.TemporaryDirectory() as tmp:
            market = MarketStore(Path(tmp) / "market.db")
            market.initialize()
            start = datetime(2026, 12, 8, 10, tzinfo=SHANGHAI)
            end = start + timedelta(minutes=5)
            first = end + timedelta(seconds=5)
            revision_time = end + timedelta(seconds=10)
            quote = Quote("SH.510300", "5m", start, end, first, D("10"), D("11"),
                          D("9"), D("10"), 1000, True)
            self.assertEqual(market.save("test", first, b"raw first", [quote])["inserted"], 1)
            revised = replace(quote, close=D("10.01"), available=revision_time)
            invalid = replace(revised, low=D("30"))
            result = market.save("test", revision_time, b"raw revision", [revised, invalid])
            self.assertEqual((result["inserted"], result["quarantined"]), (1, 1))
            self.assertEqual(len(market.observed("SH.510300", "5m", first)), 1)
            self.assertEqual(len(market.observed("SH.510300", "5m", revision_time)), 2)

import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D

from etflab.admission import Observation, assess, expected_starts
from etflab.domain import Bar, SUPPORTED


class AdmissionTest(unittest.TestCase):
    def test_exact_coverage_and_nearest_rank(self):
        sessions = [date(2026, 12, day) for day in (7, 8, 9)]
        starts = [item for day in sessions for item in expected_starts(day)]
        records = []
        for symbol in SUPPORTED:
            for index, start in enumerate(starts):
                end = start + timedelta(minutes=5)
                lag = 31 if index == 0 else 25
                bar = Bar(symbol, start, end, end + timedelta(seconds=lag), D(9), D(10),
                          D(10), 1, "sample", D(8), D(11), True)
                records.append(Observation(bar, "合成", end, True, True, True, True))
        self.assertEqual(assess(sessions[:2], records)["status"], "unverified")
        self.assertEqual(assess(sessions, records)["status"], "pass")
        delayed = replace(records[1].bar, available=records[1].bar.end + timedelta(seconds=26))
        result = assess(sessions, [records[0], replace(records[1], bar=delayed), *records[2:]])
        self.assertEqual(result["symbols"][SUPPORTED[0]]["qualified"], 17)
        self.assertEqual(result["symbols"][SUPPORTED[0]]["p95_seconds"], 26)
        self.assertEqual(result["status"], "fail")
        result = assess(sessions, [records[0], replace(records[1], inferred=True), *records[2:]])
        self.assertEqual(result["symbols"][SUPPORTED[0]]["qualified"], 16)
        self.assertEqual(result["status"], "fail")

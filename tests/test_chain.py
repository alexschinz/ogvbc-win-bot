import datetime as dt
import unittest
from zoneinfo import ZoneInfo

import run

ET = ZoneInfo("America/New_York")
EVENT = {"timezone": "America/New_York", "days": ["2026-12-11", "2026-12-12", "2026-12-13"]}


def at(y, m, d, h, mi=0):
    return dt.datetime(y, m, d, h, mi, tzinfo=ET).astimezone(dt.timezone.utc)


class ChainWindow(unittest.TestCase):
    def test_opens_6pm_night_before(self):
        self.assertFalse(run.chain_window(EVENT, at(2026, 12, 10, 17, 59))[0])
        self.assertTrue(run.chain_window(EVENT, at(2026, 12, 10, 18, 0))[0])

    def test_open_overnight_and_during(self):
        self.assertTrue(run.chain_window(EVENT, at(2026, 12, 12, 3, 0))[0])
        self.assertTrue(run.chain_window(EVENT, at(2026, 12, 13, 22, 59))[0])

    def test_closes_11pm_last_day(self):
        self.assertFalse(run.chain_window(EVENT, at(2026, 12, 13, 23, 1))[0])
        self.assertFalse(run.chain_window(EVENT, at(2026, 12, 20, 12, 0))[0])

    def test_no_days(self):
        self.assertFalse(run.chain_window({"timezone": "America/New_York", "days": []}, at(2026, 12, 12, 12))[0])


if __name__ == "__main__":
    unittest.main()

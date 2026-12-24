"""shadows.daytype: the day's type from facts known before 09:15 (review 2, 24 Dec)."""
import unittest
from datetime import date

from shadows import daytype


def rising(n=40, start=24000.0, step=20.0):
    return [start + i * step for i in range(n)]


class DayTypeTest(unittest.TestCase):
    calm, nervous = [14.0] * 25, [14.0] * 24 + [17.0]

    def test_a_big_opening_gap_wins(self):
        up = rising()
        self.assertEqual(daytype.day_type(up, up[-1] * 1.008, self.calm), "Gap up")
        self.assertEqual(daytype.day_type(up, up[-1] * 0.992, self.calm), "Gap down")

    def test_trend_and_volatility(self):
        up, down, flat = rising(), rising(step=-20.0), [24000.0, 24100.0] * 20
        self.assertEqual(daytype.day_type(up, up[-1], self.calm), "Trend up, calm")
        self.assertEqual(daytype.day_type(up, up[-1], self.nervous), "Trend up, nervous")
        self.assertEqual(daytype.day_type(down, down[-1], self.calm), "Trend down, calm")
        self.assertEqual(daytype.day_type(down, down[-1], self.nervous), "Trend down, nervous")
        self.assertEqual(daytype.day_type(flat, flat[-1], self.calm), "Flat, calm")
        self.assertEqual(daytype.day_type(flat, flat[-1], self.nervous), "Flat, nervous")
        self.assertEqual(len(daytype.TYPES), 8)

    def test_too_little_history_gives_none(self):
        self.assertIsNone(daytype.day_type(rising(15), 24300.0, self.calm))
        self.assertIsNone(daytype.day_type(rising(), None, self.calm))
        self.assertIsNone(daytype.day_type(rising(), 24800.0, [14.0] * 5))

    def test_weekly_expiry_moved_from_thursday_to_tuesday(self):
        self.assertTrue(daytype.expiry(date(2025, 8, 28)))    # a Thursday before the change
        self.assertFalse(daytype.expiry(date(2025, 8, 26)))
        self.assertTrue(daytype.expiry(date(2026, 12, 22)))   # a Tuesday after it
        self.assertFalse(daytype.expiry(date(2026, 12, 24)))


if __name__ == "__main__":
    unittest.main()

"""The replay rehearsal (T2): a recorded real day through the real intraday engine, every check must pass."""
import unittest

from scripts import replay


class ReplayTest(unittest.TestCase):
    def test_the_recorded_day_passes_every_check(self):
        checks, report = replay.run("2026-12-01")
        print("\n" + report)
        self.assertEqual([k for k, ok in checks.items() if not ok], [], report)
        self.assertEqual(set(checks), {"trades", "proposals", "stops", "square_off", "ledger", "guardian"})


class ChargesTest(unittest.TestCase):
    def test_upstox_intraday_charges(self):  # ₹20 cap on brokerage; STT on the sell, stamp duty on the buy
        self.assertEqual(replay.charges("k", 10, "intraday", "BUY", 1000.0), 12.46)  # 10 + 0.31 fees + 1.86 GST + 0.30 stamp
        self.assertEqual(replay.charges("k", 100, "intraday", "SELL", 1000.0), 52.22)  # 20 + 3.07 fees + 4.15 GST + 25 STT


if __name__ == "__main__":
    unittest.main()

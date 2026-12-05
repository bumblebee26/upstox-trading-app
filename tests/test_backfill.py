"""backtest/backfill.py: 1-minute history (Jan 2022 on) for the Nifty 500, resumable night by night."""
import tempfile
import unittest
from datetime import date, datetime

from backtest import backfill as bf
from core import storage

TODAY = date(2026, 12, 2)


def bars(day, n=3, base=100.0):
    return [{"ts": f"{day}T09:{15 + i:02d}:00+05:30", "open": base, "high": base + 1, "low": base - 1, "close": base + i,
             "volume": 10 + i} for i in range(n)]


class FakeUx:
    def __init__(self):
        self.calls = []

    def historical_candles(self, key, unit, interval, start, end):
        self.calls.append((key, unit, start, end))
        if unit == "days":
            return [{"ts": "2021-03-01T00:00:00+05:30", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 9}]
        return bars(start.isoformat()) + bars(end.isoformat())


class Packing(unittest.TestCase):
    def test_round_trip(self):
        rows = bars("2024-03-04", 2) + bars("2024-03-05", 1)
        packed = bf.pack(rows, through="2024-12")
        back = bf.unpack(packed)
        self.assertEqual(back["through"], "2024-12")
        self.assertEqual(back["days"]["2024-03-04"][1], ["09:16", 100.0, 101.0, 99.0, 101.0, 11])
        self.assertEqual(sorted(back["days"]), ["2024-03-04", "2024-03-05"])


class Plan(unittest.TestCase):
    def test_years_up_to_the_last_full_month(self):
        self.assertEqual(bf.last_full_month(TODAY), "2026-11")
        self.assertEqual(bf.year_span(2026, TODAY), (date(2026, 1, 1), date(2026, 11, 30)))
        self.assertEqual(bf.year_span(2023, TODAY), (date(2023, 1, 1), date(2023, 12, 31)))

    def test_a_finished_file_is_not_fetched_again(self):
        store, ux = storage.Local(tempfile.mkdtemp()), FakeUx()
        now = iter([datetime(2026, 12, 2, 22, 0)] * 1000)
        out = bf.run(TODAY, store, ux, {"ABC": "NSE_EQ|ABC"}, {"Nifty 50": "NSE_INDEX|Nifty 50"},
                     now=lambda: next(now), stop_at=datetime(2026, 12, 3, 6, 0))
        self.assertEqual(out["fetched"], 5 * 2 + 2)  # 2022-2026 for a stock and an index, plus two daily files
        self.assertIsNotNone(store.get("history/minutes/2022/ABC.json.gz"))
        self.assertIsNotNone(store.get("history/minutes/2026/_Nifty 50.json.gz"))
        self.assertIsNotNone(store.get("history/daily/ABC.json.gz"))
        ux.calls.clear()
        again = bf.run(TODAY, store, ux, {"ABC": "NSE_EQ|ABC"}, {"Nifty 50": "NSE_INDEX|Nifty 50"},
                       now=lambda: datetime(2026, 12, 3, 22, 0), stop_at=datetime(2026, 12, 4, 6, 0))
        self.assertEqual((again["fetched"], ux.calls), (0, []))  # all done: nothing asked

    def test_the_current_year_is_refreshed_once_a_month_has_finished(self):
        store, ux = storage.Local(tempfile.mkdtemp()), FakeUx()
        store.put("history/minutes/2026/ABC.json.gz", bf.pack(bars("2026-10-01"), through="2026-10"))
        self.assertTrue(bf.due(store, "history/minutes/2026/ABC.json.gz", "2026-11"))
        self.assertFalse(bf.due(store, "history/minutes/2026/ABC.json.gz", "2026-10"))

    def test_it_stops_at_the_deadline(self):
        store, ux = storage.Local(tempfile.mkdtemp()), FakeUx()
        out = bf.run(TODAY, store, ux, {"ABC": "NSE_EQ|ABC", "XYZ": "NSE_EQ|XYZ"}, {},
                     now=lambda: datetime(2026, 12, 3, 6, 1), stop_at=datetime(2026, 12, 3, 6, 0))
        self.assertEqual((out["fetched"], out["left"]), (0, 12))


class WindowTest(unittest.TestCase):
    def at(self, text):
        return datetime.fromisoformat(text)

    def test_weekday_windows(self):  # Wed 2 Dec 2026
        self.assertEqual(bf.stop_for(self.at("2026-12-02T01:00")), self.at("2026-12-02T06:30"))  # 5.5 hours
        self.assertEqual(bf.stop_for(self.at("2026-12-02T06:30")), self.at("2026-12-02T08:30"))  # before the brief
        self.assertIsNone(bf.stop_for(self.at("2026-12-02T08:30")))  # the trading day
        self.assertIsNone(bf.stop_for(self.at("2026-12-02T16:30")))  # shadows
        self.assertEqual(bf.stop_for(self.at("2026-12-02T18:30")), self.at("2026-12-02T19:55"))
        self.assertIsNone(bf.stop_for(self.at("2026-12-02T20:05")))  # lakehouse and forecasts
        self.assertEqual(bf.stop_for(self.at("2026-12-02T20:30")), self.at("2026-12-03T02:00"))  # 5.5 hours
        self.assertEqual(bf.window_end(self.at("2026-12-02T23:30")), self.at("2026-12-03T08:30"))  # on past midnight

    def test_weekends(self):  # Sat 5 and Sun 6 Dec
        self.assertEqual(bf.window_end(self.at("2026-12-05T08:00")), self.at("2026-12-05T08:30"))  # the 08:50 update
        self.assertIsNone(bf.stop_for(self.at("2026-12-05T09:00")))  # app update, then the 10:15 pool
        self.assertIsNone(bf.stop_for(self.at("2026-12-05T10:30")))
        self.assertEqual(bf.window_end(self.at("2026-12-05T23:00")), self.at("2026-12-07T00:00"))  # all Sunday
        self.assertEqual(bf.window_end(self.at("2026-12-06T23:00")), self.at("2026-12-07T08:30"))  # to Monday 08:30


if __name__ == "__main__":
    unittest.main()

"""appdata/forecast.py: daily price forecasts for proposed trades and holdings, for comparison only."""
import unittest
from datetime import date, datetime
from pathlib import Path

from appdata import forecast

DAY = date(2026, 12, 1)


def bar(t, close, day="2026-12-01"):
    return {"ts": f"{day}T{t}:00+05:30", "open": close, "high": close, "low": close, "close": close}


class NoPeekingTest(unittest.TestCase):
    def test_only_bars_finished_before_the_proposal_are_used(self):
        bars = [bar("10:05", 100), bar("10:10", 101), bar("10:15", 102)]
        kept = forecast.before(bars, datetime.fromisoformat("2026-12-01T10:17:00+05:30"))
        self.assertEqual([b["close"] for b in kept], [100, 101])  # the 10:15 bar ends at 10:20, after 10:17

    def test_a_bar_ending_exactly_at_the_proposal_is_used(self):
        kept = forecast.before([bar("10:10", 101)], datetime.fromisoformat("2026-12-01T10:15:00+05:30"))
        self.assertEqual(len(kept), 1)


class TimesTest(unittest.TestCase):
    def test_every_time_format_reads_as_india_time(self):
        for t in ("10:05", "10:05:00", "2026-12-01T10:05:00", "2026-12-01 10:05:00", "2026-12-01T10:05:00+05:30"):
            self.assertEqual(forecast._at(DAY, t), datetime.fromisoformat("2026-12-01T10:05:00+05:30"), t)


class StepsTest(unittest.TestCase):
    def test_intraday_steps_run_to_the_bar_ending_at_1515(self):
        last = datetime.fromisoformat("2026-12-01T14:40:00+05:30")  # bar 14:40-14:45 is the last one seen
        self.assertEqual(forecast.intraday_steps(last), 6)  # bars starting 14:45 ... 15:10
        self.assertEqual(forecast.step_time(last, 1), "2026-12-01T14:50")  # step 1 = the 14:45 bar's close
        self.assertEqual(forecast.step_time(last, 6), "2026-12-01T15:15")

    def test_no_steps_after_the_exit(self):
        self.assertEqual(forecast.intraday_steps(datetime.fromisoformat("2026-12-01T15:10:00+05:30")), 0)

    def test_overnight_gaps_are_renumbered_into_one_series(self):
        series = forecast.renumber([bar("15:25", 99, "2026-11-30"), bar("09:15", 100)])
        self.assertEqual(series, [("2099-12-31 23:50:00", 99), ("2099-12-31 23:55:00", 100)])


class IntradayInputsTest(unittest.TestCase):
    def test_history_stops_at_the_proposal_and_actuals_come_after(self):
        bars = [bar(f"{9 + (15 + 5 * i) // 60:02d}:{(15 + 5 * i) % 60:02d}", 100 + i, "2026-11-30") for i in range(75)]
        bars += [bar(f"{9 + (15 + 5 * i) // 60:02d}:{(15 + 5 * i) % 60:02d}", 200 + i) for i in range(75)]
        item = {"pool": "intraday", "source": "ai", "ref": "R1", "symbol": "TCS", "side": "BUY", "stop": None,
                "target": None, "start_at": "2026-12-01T10:17:00+05:30", "start_price": 212.0}
        keep, observed, actuals = forecast._intraday(DAY, [item], lambda s: bars)
        self.assertEqual(observed[-1][2], 211)  # the 10:10 bar (closes 10:15) is the last one seen
        self.assertEqual(len(observed), 75 + 12)
        self.assertEqual(actuals[0], ("i0", 1, "2026-12-01T10:20", 212))  # step 1: the 10:15 bar's close
        self.assertEqual(keep[0]["last_step"], 60)  # to the bar ending at 15:15
        self.assertEqual(actuals[-1][1:3], (60, "2026-12-01T15:15"))


    def test_a_proposal_time_without_its_zone_is_india_time(self):
        # the engine writes "at" without a zone (India time); the live job crashed comparing it (2 Dec)
        bars = [bar(f"{9 + (15 + 5 * i) // 60:02d}:{(15 + 5 * i) % 60:02d}", 100 + i, "2026-11-30") for i in range(75)]
        bars += [bar(f"{9 + (15 + 5 * i) // 60:02d}:{(15 + 5 * i) % 60:02d}", 200 + i) for i in range(75)]
        item = {"pool": "intraday", "source": "ai", "ref": "R1", "symbol": "TCS", "side": "BUY", "stop": None,
                "target": None, "start_at": "2026-12-01T10:17:00", "start_price": 212.0}
        keep, observed, _ = forecast._intraday(DAY, [item], lambda s: bars)
        self.assertEqual((observed[-1][2], keep[0]["last_step"]), (211, 60))


class TargetsTest(unittest.TestCase):
    def test_every_kind_of_proposal_and_holding_is_forecast_once(self):
        events = [
            {"pool": "intraday", "event": "review", "review_id": "R1", "symbol": "TCS", "side": "SELL",
             "at_ist": "2026-12-01T10:17:00+05:30", "entry": 3500.0, "stop": 3520.0, "target": 3460.0},
            {"pool": "intraday", "event": "fill", "review_id": "R1", "symbol": "TCS"},
            {"pool": "intraday", "event": "review", "review_id": "R2", "symbol": "INFY", "side": "BUY",  # vetoed: none
             "at_ist": "2026-12-01T10:22:00+05:30", "entry": 1600.0, "stop": 1590.0, "target": 1620.0},
            {"pool": "swing", "event": "decision",
             "final": '{"buys": [{"symbol": "INFY", "stop": 1500, "target": 1700}], "sells": [{"symbol": "ITC"}]}'},
        ]
        states = {"swing": {"positions": {"ITC": {"opened_at": "2026-11-20T09:20:00+05:30", "stop": 400.0, "target": 480.0}}},
                  "long_term": {"positions": {}}}
        ledgers = {"S03": {"holdings": {"HDFCBANK": {"day": "2026-11-25", "stop": 1600.0}}}, "L01": {"holdings": {}}}
        shadow_trades = [{"symbol": "SBIN", "side": "BUY", "entry_time": f"10:{m:02d}", "entry": 800.0 + m}
                         for m in range(0, 35, 5)]  # 7 trades of the best intraday shadow
        got = forecast.targets(DAY, events, states, ledgers, {"swing": "S03", "long_term": "L01"}, "ORB-15", shadow_trades)
        key = {(t["pool"], t["source"], t["symbol"]): t for t in got}
        self.assertEqual(key[("intraday", "ai", "TCS")]["side"], "SELL")
        self.assertEqual(key[("intraday", "ai", "TCS")]["start_price"], 3500.0)
        self.assertNotIn(("intraday", "ai", "INFY"), key)  # only trades actually taken (14 Dec)
        self.assertEqual(sum(1 for t in got if t["pool"] == "intraday" and t["source"] == "shadow"), 5)  # top 5
        self.assertEqual(key[("swing", "ai", "INFY")]["side"], "BUY")
        self.assertEqual(key[("swing", "ai", "ITC")]["side"], "SELL")  # a sell plan wins over the holding: one row
        self.assertEqual(key[("swing", "shadow", "HDFCBANK")]["ref"], "S03 2026-11-25")
        self.assertEqual(len(got), len({(t["pool"], t["source"], t["ref"]) for t in got}))  # one row each

    def test_horizons(self):
        self.assertEqual(forecast.STEPS, {"swing": 10, "long_term": 20})


class SqlTest(unittest.TestCase):
    def test_daily_sql_uses_every_close_up_to_the_day_and_the_new_model(self):
        q = forecast.daily_sql(DAY, [{"pool": "swing", "source": "ai", "ref": "INFY", "symbol": "INFY", "side": "BUY",
                                      "stop": 1500.0, "target": 1700.0, "start_at": None, "start_price": None}])
        self.assertIn("e.day <= DATE'2026-12-01'", q)
        self.assertIn("version => '2'", q)
        self.assertIn("prediction_interval_width => 0.8", q)
        self.assertEqual(forecast.clear_sql(DAY, "day"),
                         "DELETE FROM upx.gold.forecasts WHERE made_on = DATE'2026-12-01' AND unit = 'day'")

    def test_quotes_in_names_cannot_break_the_sql(self):
        self.assertEqual(forecast.lit("M&M's"), "'M&M''s'")
        self.assertEqual(forecast.lit(None), "NULL")


class LiveAndEveningTest(unittest.TestCase):
    def test_a_forecast_already_saved_is_never_saved_again(self):  # the live job and the 20:05 run share the table
        q = forecast.intraday_sql(DAY, [{"k": "i0", "pool": "intraday", "source": "ai", "ref": "R1", "symbol": "TCS",
                                         "side": "BUY", "stop": None, "target": None, "start_at": "x", "start_price": 1.0,
                                         "last_step": 3, "last_at": "2026-12-01T10:10"}], [("i0", "2099-12-31 23:55:00", 1.0)], [])
        self.assertIn("NOT EXISTS", q)
        self.assertIn("timestampadd(MINUTE", q)  # every step gets its time, not only those with a price yet

    def test_the_evening_fills_in_the_actual_prices(self):
        q = forecast.fill_sql(DAY, [("ai", "R'1", 2, 101.5)])
        self.assertIn("MERGE INTO upx.gold.forecasts", q)
        self.assertIn("('ai', 'R''1', 2, 101.5)", q)
        self.assertIn("t.made_on = DATE'2026-12-01'", q)


class KeptFromTheAiTest(unittest.TestCase):
    def test_no_trading_code_reads_the_forecasts(self):
        root = Path(__file__).resolve().parent.parent
        for f in list((root / "trader").rglob("*.py")) + list((root / "shadows").rglob("*.py")):
            self.assertNotIn("forecast", f.read_text().lower(), f"{f} must never read the forecasts")


if __name__ == "__main__":
    unittest.main()

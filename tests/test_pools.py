"""trader.pools: the daily swing and long-term job, end to end over two days with fakes."""
import tempfile
import unittest
from datetime import datetime

from core import journal, storage
from trader import pools


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def uptrend(n=260, start=400.0):
    return [{"ts": f"2026-{1 + i // 28 % 12:02d}-{1 + i % 28:02d}T00:00:00+05:30", "open": start + i * 0.5,
             "high": start + i * 0.5 + 3, "low": start + i * 0.5 - 3, "close": start + i * 0.5 + (2 if i % 2 else -2),
             "volume": 10 ** 6} for i in range(n)]


class FakeUx:
    def __init__(self):
        self.q = {"NSE_EQ|ABC": {"open": 530.0, "close": 532.0}, "NSE_EQ|XYZ": {"open": 300.0, "close": 301.0}}
        self.hols = []
        self.headlines = {}

    def instruments(self):
        return {"eq": {"ABC": {"key": "NSE_EQ|ABC", "isin": "INEABC", "name": "ABC LIMITED"},
                       "XYZ": {"key": "NSE_EQ|XYZ", "isin": "INEXYZ", "name": "XYZ LIMITED"}},
                "index": {}}

    def holidays(self):
        return self.hols

    def quotes(self, keys):
        return {k: {"instrument_token": k, "last_price": self.q[k]["close"], "ohlc": {"open": self.q[k]["open"]},
                    "net_change": 0.0, "depth": {}} for k in keys if k in self.q}

    def historical_candles(self, key, unit, interval, start, end):
        return uptrend()

    def fundamentals(self, isin, kind, **params):
        if kind == "balance-sheet":  # total liabilities against equity: ABC 0.5, XYZ 3.0
            return {"history": [{"total_asset": 150 if isin == "INEABC" else 400, "total_liability": 50 if isin == "INEABC" else 300,
                                 "period": "Mar 2026"}]}
        return [{"name": "P/E", "company_value": "20", "sector_value": "30"},
                {"name": "ROCE", "company_value": "25%", "sector_value": "15%"},
                {"name": "ROE", "company_value": "20%", "sector_value": "15%"}]

    def news(self, keys):
        self.news_asked = keys
        return self.headlines


def inputs(day, symbols=("ABC", "XYZ")):
    """brief/pools.json as the 20:05 export writes it: ABC in an uptrend with a filing, XYZ also up."""
    return {"exported_on": day, "data_day": day,
            "watchlist": [{"day": day, "symbol": s, "close": 532.0, "trend": "up", "near_high": True, "near_low": False,
                           "score": 9 - i, "reason": "at its 52-week high"} for i, s in enumerate(symbols)],
            "deals": [], "meetings": [{"symbol": "ABC", "day": "2026-12-22", "purpose": "Financial Results"}],
            "filings": [{"symbol": "ABC", "filed_at": f"{day}T18:00:00+05:30", "what": "Order win", "detail": "₹900 cr order"}]}


def downtrend(n=260, start=700.0):
    return [dict(r, close=start - i * 0.5) for i, r in enumerate(uptrend(n))]


class FakeTg:
    def __init__(self):
        self.sent = []

    def send(self, text, buttons=None, reply_to=None, now_ist=None):
        self.sent.append(text)
        return len(self.sent)


class PoolsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = storage.Local(self.dir)
        self.ux, self.tg = FakeUx(), FakeTg()
        self.clock = Clock(datetime(2026, 12, 14, 20, 45))  # Monday
        self.plans, self.slept = [], []
        self.final = {"buys": [{"symbol": "ABC", "stop": 500.0, "target": 600.0, "why": "trend",
                                "fundamental": "ROCE 25%, P/E 20 against the sector's 30",
                                "news": "filed a ₹900 cr order win on 14 Dec"}], "sells": [], "stops": [], "notes": "kept the buy"}
        self.fresh = True  # the 20:05 export has run today

    def job(self, pool="swing"):
        if self.fresh:
            storage.put_json("brief/pools.json", inputs(self.clock.t.date().isoformat()), store=self.store)
        return pools.DeliveryPool(pool, store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                                  decide_fn=lambda pool, ctx: self.plans.append(ctx) or self.final,
                                  charges=lambda key, qty, pool, side, price: 20.0, sleep=self.slept.append,
                                  members={"ABC": {"industry": "IT"}, "XYZ": {"industry": "Auto"}})

    def events(self, day, name):
        return [e for e in journal.read(day, base_dir=self.dir, name="swing") if e["event"] == name]

    def test_decision_today_fill_at_next_open(self):
        out = self.job().run_day()
        self.assertEqual(out["pending"], [{"side": "BUY", "symbol": "ABC", "qty": 28, "stop": 500.0, "target": 600.0,
                                           "why": "trend", "fundamental": "ROCE 25%, P/E 20 against the sector's 30",
                                           "news": "filed a ₹900 cr order win on 14 Dec"}])  # 25% of ₹60,000 at ₹532
        self.assertIn("ABC", self.plans[0]["candidates"][0]["symbol"])
        self.assertIn("📈 Swing", self.tg.sent[-1])
        self.clock.t = datetime(2026, 12, 15, 20, 45)
        self.final = {"buys": [], "sells": [], "stops": [], "notes": "-"}
        self.job().run_day()
        st = storage.get_json("state/swing.json", store=self.store)
        self.assertEqual(st["positions"]["ABC"]["fill_price"], pools.ledger.slip(530.0, "BUY"))  # today's open + slippage
        self.assertEqual(self.events("2026-12-15", "fill")[0]["pool"], "swing")

    def test_value_counts_holdings_at_todays_close(self):
        self.job().run_day()
        self.clock.t = datetime(2026, 12, 15, 20, 45)
        self.final = {"buys": [], "sells": [], "stops": [], "notes": "-"}
        self.ux.q["NSE_EQ|ABC"] = {"open": 530.0, "close": 540.0}
        self.job().run_day()
        st = storage.get_json("state/swing.json", store=self.store)
        p = st["positions"]["ABC"]
        self.assertEqual(st["balance"], 60000.0)  # nothing sold yet
        self.assertEqual(st["value"], round(60000.0 + (540.0 - p["fill_price"]) * p["qty"], 2))
        self.assertEqual(st["value_day"], "2026-12-15")
        self.assertIn("value with holdings at today's close", self.tg.sent[-1])

    def test_stop_fires_on_the_close(self):
        self.job().run_day()
        self.clock.t = datetime(2026, 12, 15, 20, 45)
        self.final = {"buys": [], "sells": [], "stops": [], "notes": "-"}
        self.job().run_day()
        self.ux.q["NSE_EQ|ABC"] = {"open": 505.0, "close": 498.0}  # closes under the ₹500 stop
        self.clock.t = datetime(2026, 12, 16, 20, 45)
        self.job().run_day()
        ex = self.events("2026-12-16", "exit")[0]
        self.assertEqual((ex["reason"], ex["price"]), ("stop", 497.75))

    def test_stops_tighten_never_widen_and_sells_fill_next_open(self):
        self.job().run_day()
        self.clock.t = datetime(2026, 12, 15, 20, 45)
        self.final = {"buys": [], "sells": [], "stops": [{"symbol": "ABC", "new_stop": 490.0, "why": "room"}],
                      "notes": "-"}
        out = self.job().run_day()
        self.assertIn("never widen", " ".join(out["notes"]))
        self.final = {"buys": [], "sells": [{"symbol": "ABC", "why": "trend broke"}], "stops": [], "notes": "-"}
        self.clock.t = datetime(2026, 12, 16, 20, 45)
        self.job().run_day()
        self.clock.t = datetime(2026, 12, 17, 20, 45)
        self.final = {"buys": [], "sells": [], "stops": [], "notes": "-"}
        self.job().run_day()
        self.assertEqual(self.events("2026-12-17", "exit")[0]["reason"], "ai_sell")

    def test_gate_blocks_a_bad_buy(self):
        self.final = {"buys": [{"symbol": "ABC", "stop": 540.0, "target": 600.0, "why": "-"}], "sells": [], "stops": [],
                      "notes": "-"}  # stop above the price
        out = self.job().run_day()
        self.assertEqual(out["pending"], [])
        self.assertTrue(any("ABC" in n for n in out["notes"]))

    def test_weekend_swing_does_nothing_long_term_reviews_on_saturday(self):
        self.clock.t = datetime(2026, 12, 19, 10, 15)  # Saturday
        self.assertEqual(self.job("swing").run_day(), {"skipped": "weekend"})
        out = self.job("long_term").run_day()
        self.assertEqual(len(self.plans), 1)
        self.assertTrue(self.plans[0]["daily"])  # long-term candidates come with daily prices to set a stop from
        self.assertEqual(out["pending"][0]["symbol"], "ABC")  # filled at Monday's open

    def test_long_term_weekday_without_news_makes_no_decision(self):
        self.job("long_term").run_day()
        self.assertEqual(self.plans, [])

    def test_a_manual_decide_now_run_decides_on_a_weekday(self):
        job = self.job("long_term")
        job.decide_now = True  # only set by a hand-started run (python -m trader.pools long_term --decide-now)
        job.run_day()
        self.assertEqual(len(self.plans), 1)

    def test_a_failed_decision_still_saves_the_days_fills(self):
        self.job().run_day()
        self.clock.t = datetime(2026, 12, 15, 20, 45)
        job = self.job()
        job.decide_fn = lambda pool, ctx: (_ for _ in ()).throw(TimeoutError("claude took too long"))
        out = job.run_day()
        st = storage.get_json("state/swing.json", store=self.store)
        self.assertIn("ABC", st["positions"])  # the fill at today's open is kept
        self.assertEqual(st["pending"], [])
        self.assertFalse(out["decided"])
        self.assertIn("decision failed", " ".join(out["notes"]))

    def test_swing_picks_from_the_lakehouse_and_drops_heavy_borrowers(self):
        self.ux.headlines = {"NSE_EQ|ABC": [{"heading": "ABC wins order", "published_time": 1765700000000}]}
        self.job().run_day()
        c = self.plans[0]["candidates"]
        self.assertEqual([x["symbol"] for x in c], ["ABC"])  # XYZ's liabilities are 3x its equity
        self.assertEqual(c[0]["liabilities_to_equity"], 0.5)
        self.assertEqual(c[0]["filings"][0]["what"], "Order win")
        self.assertEqual(c[0]["results_on"], "2026-12-22")
        self.assertEqual(c[0]["gold_reason"], "at its 52-week high")
        self.assertNotIn("council", self.events("2026-12-14", "decision")[0])  # no council any more

    def test_candidates_carry_upstox_close_and_a_gap_is_flagged(self):
        # 16 Dec: the watchlist said PWL ₹139.6 while Upstox's daily prices said ₹145.32
        self.ux.q["NSE_EQ|ABC"]["close"] = 545.0  # the watchlist says 532.0: 2.4% apart
        self.job().run_day()
        self.assertEqual(self.plans[0]["candidates"][0]["close"], 545.0)
        self.assertTrue(any("ABC: watchlist close ₹532.00, Upstox ₹545.00" in t for t in self.tg.sent))

    def test_the_report_links_each_ordered_stock(self):
        self.job().run_day()
        self.assertIn("ABC Upstox ↗ https://upstox.com/stocks/abc-limited/INEABC", self.tg.sent[-1])  # isolation-ok

    def test_a_small_gap_is_not_flagged(self):
        self.ux.q["NSE_EQ|ABC"]["close"] = 534.0  # 0.4% apart
        self.job().run_day()
        self.assertEqual(self.plans[0]["candidates"][0]["close"], 534.0)
        self.assertFalse(any("watchlist close" in t for t in self.tg.sent))

    def test_a_buy_needs_a_fundamental_and_a_news_fact(self):
        for missing in ("fundamental", "news"):
            self.final["buys"][0][missing] = ""
            out = self.job().run_day()
            self.assertEqual(out["pending"], [])
            self.assertIn("needs a fundamental and a news fact", " ".join(out["notes"]))
            self.final["buys"][0][missing] = "something long enough"

    def test_a_buy_needs_news_filings_or_deals_on_record(self):
        storage.put_json("brief/pools.json", inputs("2026-12-14") | {"filings": []}, store=self.store)
        self.fresh = False
        out = self.job().run_day()
        self.assertEqual(out["pending"], [])
        self.assertIn("no news, filing or deal", " ".join(out["notes"]))

    def test_long_term_trend_rule(self):
        # Review 2 (24 Dec): VAML was bought with no 200-day history, in a downtrend.
        self.assertIn("200", pools.long_term_trend(uptrend(150), 532.0))              # too little history: waits
        self.assertIsNone(pools.long_term_trend(uptrend(), 532.0))                     # above its 200-day average
        self.assertIn("downtrend", pools.long_term_trend(downtrend(), 570.0))
        dip = [dict(r, close=500.0 if i < 150 else 800.0) for i, r in enumerate(uptrend(200))]  # 200-day 575, 50-day 800
        self.assertIsNone(pools.long_term_trend(dip, 560.0))  # under the 200-day average, but not in a downtrend

    def test_a_long_term_buy_in_a_downtrend_is_refused(self):
        self.ux.historical_candles = lambda *a: downtrend()
        self.clock.t = datetime(2026, 12, 19, 10, 15)  # Saturday review
        out = self.job("long_term").run_day()
        self.assertEqual(out["pending"], [])
        self.assertIn("ABC: buy refused (below its 200-day average", " ".join(out["notes"]))
        self.assertIn("downtrend", str(self.plans[0]["candidates"][0]["trend_200d"]))  # the AI sees it first

    def test_a_long_term_buy_resting_on_an_event_is_flagged(self):
        self.final["buys"][0]["news"] = "board meeting on 22 Dec to consider a buyback"
        self.clock.t = datetime(2026, 12, 19, 10, 15)
        out = self.job("long_term").run_day()
        self.assertEqual(out["pending"][0]["symbol"], "ABC")  # flagged, not refused: the AI judges "only"
        self.assertIn("⚠️ ABC: the news fact is an upcoming event", " ".join(out["notes"]))

    def test_the_long_term_prompt_rules_out_event_only_buys(self):
        self.assertIn("near-term event", pools.extra_rules("long_term"))
        self.assertEqual(pools.extra_rules("swing"), "")

    def test_waits_for_the_evening_export_then_uses_the_last_one(self):
        storage.put_json("brief/pools.json", inputs("2026-12-11"), store=self.store)
        self.fresh = False
        out = self.job().run_day()
        self.assertEqual(len(self.slept), 30)  # 30 minutes, a check a minute
        self.assertIn("lakehouse data from 11 Dec", " ".join(out["notes"]))
        self.assertEqual(len(self.plans), 1)

    def test_holiday(self):
        self.ux.hols = [{"date": "2026-12-14", "holiday_type": "TRADING_HOLIDAY", "closed_exchanges": ["NSE"],
                         "description": "Festival"}]
        self.assertEqual(self.job().run_day(), {"skipped": "Festival"})


if __name__ == "__main__":
    unittest.main()

"""shadows.run: the daily intraday shadow job with fake Upstox and Telegram."""
import tempfile
import unittest
from datetime import datetime

from core import journal, storage
from shadows import run
from tests.test_shadow_intraday import minute_day


def daily_rows(n=230, close=100.0):
    return [{"ts": f"2026-{(d // 28) % 11 + 1:02d}-{d % 28 + 1:02d}T00:00:00+05:30", "open": close, "high": close + 1,
             "low": close - 1, "close": close, "volume": 10 ** 7} for d in range(n)]


class FakeUx:
    def __init__(self):
        self.charge_calls = 0
        self.path = [100.0] * 20 + [100.0 + 0.1 * i for i in range(1, 30)] + [103.0] * 326

    def instruments(self):
        return {"eq": {"ABC": {"key": "NSE_EQ|ABC"}, "TINY": {"key": "NSE_EQ|TINY"}},
                "index": {"Nifty 50": "NSE_INDEX|Nifty 50", "India VIX": "NSE_INDEX|India VIX",
                          "Nifty IT": "NSE_INDEX|Nifty IT", "Nifty 500": "NSE_INDEX|Nifty 500"}}

    def holidays(self):
        return []

    def historical_candles(self, key, unit, interval, start, end):
        rows = daily_rows()
        if key == "NSE_EQ|TINY":
            for r in rows:
                r["volume"] = 1000  # ₹1 lakh a day: fails the ₹50 crore turnover guardrail
        if key == "NSE_INDEX|India VIX":
            for r in rows:
                r["close"] = 14.0
        return rows

    def intraday_candles(self, key, minutes=1):
        return minute_day(self.path, vol_at={i: 9000 for i in range(20, 50)})

    def charges(self, *a):
        self.charge_calls += 1
        return {"total": 8.0}


class FakeTg:
    def __init__(self):
        self.sent = []

    def send(self, text, buttons=None, reply_to=None, now_ist=None):
        self.sent.append(text)


class RunTest(unittest.TestCase):
    def test_runs_every_variant_on_the_liquid_universe_and_saves_results(self):
        store, ux, tg = storage.Local(tempfile.mkdtemp()), FakeUx(), FakeTg()
        out = run.run_day(now=datetime(2026, 12, 14, 16, 10), store=store, ux=ux, tg=tg,
                          members={"ABC": {"industry": "Information Technology"}, "TINY": {"industry": "Textiles"}},
                          charges=lambda key, qty, pool, side, price: ux.charges(key) and 8.0)
        saved = storage.get_json("shadows/intraday/2026-12-14.json", store=store)
        self.assertEqual(saved["universe"], ["ABC"])
        self.assertEqual(len(saved["variants"]), 84)  # 82 rule variants + A01 and A02
        self.assertIn("day_type", saved)  # review 2: each day's type, for ranking strategies by type of day
        self.assertIn("expiry", saved)
        self.assertGreater(out["trades"], 0)
        e05 = saved["variants"]["E05-X1"]
        self.assertEqual(e05["trades"][0]["symbol"], "ABC")
        self.assertIn("🧪 Shadows", tg.sent[-1])
        self.assertLess(ux.charge_calls, 2 * out["trades"])  # identical orders are priced once

    def test_ai_split_tests_replay_the_ais_real_entries(self):
        store, ux, tg = storage.Local(tempfile.mkdtemp()), FakeUx(), FakeTg()
        local = tempfile.mkdtemp()
        journal.append("2026-12-14", "review", base_dir=local, mirror=store, review_id="ABC-092000", symbol="ABC",
                       key="NSE_EQ|ABC", side="BUY", stop=99.0, at="2026-12-14T09:33:40")
        journal.append("2026-12-14", "fill", base_dir=local, mirror=store, review_id="ABC-092000", symbol="ABC",
                       side="BUY", qty=10, price=100.0, at="2026-12-14T09:35:20")
        run.run_day(now=datetime(2026, 12, 14, 16, 10), store=store, ux=ux, tg=tg,
                    members={"ABC": {"industry": "Information Technology"}}, charges=lambda *a: 8.0)
        day = storage.get_json("shadows/intraday/2026-12-14.json", store=store)
        self.assertEqual([o["review_id"] for o in day["taken_reviews"]], ["ABC-092000"])  # and in the journal:
        self.assertIn('"event": "taken_outcome"', store.get("journal/2026-12-14.jsonl").decode())
        saved = day["variants"]
        self.assertEqual([t["entry_time"][11:16] for t in saved["A01"]["trades"]], ["09:36"])
        self.assertEqual(len(saved["A02"]["trades"]), 1)
        self.assertNotEqual(saved["A01"]["trades"][0]["exit_reason"], saved["A02"]["trades"][0]["exit_reason"])

    def test_holiday_and_weekend_skip(self):
        ux = FakeUx()
        ux.holidays = lambda: [{"date": "2026-12-14", "holiday_type": "TRADING_HOLIDAY", "closed_exchanges": ["NSE"]}]
        self.assertIn("skipped", run.run_day(now=datetime(2026, 12, 14, 16, 10), store=storage.Local(tempfile.mkdtemp()),
                                             ux=ux, tg=FakeTg(), members={}, charges=lambda *a: 8.0))
        self.assertIn("skipped", run.run_day(now=datetime(2026, 12, 19, 16, 10), store=storage.Local(tempfile.mkdtemp()),
                                             ux=FakeUx(), tg=FakeTg(), members={}, charges=lambda *a: 8.0))


if __name__ == "__main__":
    unittest.main()


class GateVetoTest(unittest.TestCase):
    def test_real_veto_texts_from_22_to_24_dec(self):
        for why in ("Gate cool-off until 14:07", "5 positions already open, which is the gate's limit",
                    "VMM is already open in the same sector (Consumer Services) and the gate allows only one",
                    "The 10-trade day limit is used up; price 2706 is also still below the day's VWAP"):
            self.assertTrue(run.GATE_VETO.search(why), why)
        for why in ("Chasing: 0.71 above the 15-minute range high 56.0, over the 1 ATR limit; 15-minute RSI 87",
                    "Daily EMA50 564.47 and day high 564.8 just overhead, held below since 12:30", "15m downtrend"):
            self.assertIsNone(run.GATE_VETO.search(why), why)


class SkippedReviewsTest(unittest.TestCase):
    """What a reviewed-but-skipped trade would have done: entry, stop and target as reviewed, from the next minute."""

    def test_replays_only_reviews_that_never_filled(self):
        from tests.test_shadow_sim import m, flat_after
        events = [
            {"event": "review", "review_id": "AAA-1", "symbol": "AAA", "key": "K|AAA", "side": "BUY",
             "at": "2026-12-14T10:00:30", "entry": 100.0, "stop": 99.0, "target": 102.0,
             "council": {"yes_pct": 43.0}, "take_from_pct": 44.0, "setup": "Opening range breakout"},
            {"event": "skip", "review_id": "AAA-1"},
            {"event": "review", "review_id": "BBB-1", "symbol": "BBB", "key": "K|BBB", "side": "BUY",
             "at": "2026-12-14T10:00:30", "entry": 100.0, "stop": 99.0, "target": 102.0, "council": {"yes_pct": 60}},
            {"event": "fill", "review_id": "BBB-1", "at": "2026-12-14T10:01:00"},
        ]
        candles = {"K|AAA": [m("10:01", 100, 100.2, 99.9, 100.1), m("10:02", 100.1, 102.5, 100, 102.4)]
                   + flat_after("10:03", 102.4)}
        out = run.skipped_outcomes(events, candles)
        self.assertEqual([o["symbol"] for o in out], ["AAA"])
        self.assertEqual(out[0]["exit_reason"], "target")
        self.assertTrue(out[0]["reached_target"])
        self.assertEqual(out[0]["council_yes_pct"], 43.0)
        self.assertGreater(out[0]["r"], 1.5)

    def test_a_vetoed_signal_is_replayed_with_its_own_exit_rule(self):
        from tests.test_shadow_sim import m, flat_after
        events = [{"event": "review", "review_id": "AAA-1", "symbol": "AAA", "key": "K|AAA", "side": "BUY",
                   "at": "2026-12-14T10:00:30", "entry": 100.0, "stop": 99.0, "target": 102.0, "setup": "VWAP reclaim",
                   "exit_rule": "X3", "council": None},
                  {"event": "skipped", "review_id": "AAA-1", "why": "results at 14:00 today", "veto": True}]
        candles = {"K|AAA": [m("10:01", 100, 100.2, 99.9, 100.1)] + flat_after("10:02", 102.4)}  # no target with X3
        o = run.skipped_outcomes(events, candles)[0]
        self.assertEqual((o["exit_rule"], o["exit_reason"], o["vetoed"]), ("X3", "square_off", True))
        self.assertEqual(run.outcome_line(o), f"AAA (VWAP reclaim, exit X3): vetoed (results at 14:00 today); "
                                              f"had it been taken: square_off, {o['r']:+.2f}R")

    def test_a_taken_trade_is_replayed_exactly_like_a_vetoed_one(self):
        # January's test (25 Dec): do the AI's choices beat the signals it vetoed? Both sides need the same replay;
        # the real fill comes later and may be closed early, so its result is kept beside the replay.
        from shadows import sim
        from tests.test_shadow_sim import m, flat_after
        def review(rid):
            return {"event": "review", "review_id": rid, "symbol": "AAA", "key": "K|AAA", "side": "BUY", "council": None,
                    "at": "2026-12-14T10:00:30", "entry": 500.0, "stop": 499.0, "setup": "First pullback", "exit_rule": "X4"}
        events = [review("T"), {"event": "fill", "review_id": "T", "price": 502.0, "qty": 20, "at": "2026-12-14T10:02:00"},
                  {"event": "exit", "review_id": "T", "net_rs": -60.0, "reason": "owner_exit"},
                  review("V"), {"event": "skipped", "review_id": "V", "why": "chasing", "veto": True},
                  review("G"), {"event": "blocked_by_risk_gate", "signal_id": "G", "reason": "max 5 open positions reached"},
                  review("L"), {"event": "skipped", "review_id": "L", "veto": True,
                                "why": "5 positions already open (limit); daily EMA50 overhead"}]
        candles = {"K|AAA": [m("10:01", 500, 500.2, 499.9, 500.1)] + flat_after("10:02", 505.0)}
        taken = run.taken_outcomes(events, candles)
        self.assertEqual([o["review_id"] for o in taken], ["T"])
        t = taken[0]
        skipped = {o["review_id"]: o for o in run.skipped_outcomes(events, candles)}
        self.assertEqual(set(skipped), {"V", "G", "L"})
        for k in ("stop", "exit_rule", "exit_reason", "r", "r_before_costs"):
            self.assertEqual(t[k], skipped["V"][k], k)
        stop = sim.floor_stop(500.0, 499.0, "BUY")
        self.assertEqual((t["real_net_rs"], t["real_exit"]), (-60.0, "owner_exit"))
        self.assertEqual(t["real_r"], round(-60.0 / ((502.0 - stop) * 20), 2))
        self.assertEqual((skipped["V"]["vetoed"], skipped["V"]["blocked"]), (True, None))
        self.assertEqual((skipped["G"]["vetoed"], skipped["G"]["blocked"]), (False, "max 5 open positions reached"))
        # An AI veto that names a gate limit isn't its judgement of the trade: marked, so January can leave it out.
        self.assertEqual((skipped["V"]["gate_veto"], skipped["L"]["gate_veto"]), (False, True))

    def test_a_signal_is_judged_on_the_live_stop_floor_and_after_costs(self):
        # Review 2 (24 Dec): vetoes were judged on the setups' narrow stops and before costs; live trades get the cost
        # floor (about 1.4% away) and pay charges, so a veto is judged against that trade.
        from shadows import sim
        from tests.test_shadow_sim import m, flat_after
        events = [{"event": "review", "review_id": "AAA-1", "symbol": "AAA", "key": "K|AAA", "side": "BUY",
                   "at": "2026-12-14T10:00:30", "entry": 500.0, "stop": 499.0, "setup": "First pullback",
                   "exit_rule": "X4"},
                  {"event": "skipped", "review_id": "AAA-1", "why": "chasing", "veto": True}]
        candles = {"K|AAA": [m("10:01", 500, 500.2, 499.9, 500.1)] + flat_after("10:02", 505.0)}
        o = run.skipped_outcomes(events, candles)[0]
        stop = sim.floor_stop(500.0, 499.0, "BUY")
        self.assertEqual(o["stop"], stop)                       # not the signal's 499
        self.assertEqual(o["exit_reason"], "square_off")        # 505 is short of a 2R target on the wide stop
        risk = sim._slip(500.0, "BUY") - stop
        self.assertLess(o["r"], o["r_before_costs"])
        self.assertAlmostEqual(o["r_before_costs"], round((sim._slip(505.0, "SELL") - sim._slip(500.0, "BUY")) / risk, 2), places=2)

    def test_outcome_lines_read_plainly(self):
        line = run.outcome_line({"symbol": "SWIGGY", "setup": "Opening range breakout", "council_yes_pct": 40.0,
                                 "take_from_pct": 48.8, "exit_reason": "stop", "r": -1.0})
        self.assertEqual(line, "SWIGGY (Opening range breakout): council 40.0% vs 48.8% needed; "
                               "had it been taken: stop, -1.00R")



class ExitChoiceTest(unittest.TestCase):
    def test_friday_writes_each_setups_exit_from_the_shadow_days(self):
        store = storage.Local(tempfile.mkdtemp())
        trades = {"E02-X3": [{"r": 0.4}] * 20, "E02-X4": [{"r": 0.1}] * 20}
        for d in ("2026-12-10", "2026-12-11"):
            storage.put_json(f"shadows/intraday/{d}.json", {"day": d, "stop_floor": True,
                                                            "variants": {k: {"trades": v} for k, v in trades.items()}},
                             store=store)
        out = run.weekly_exit_choice(store, "2026-12-11")
        saved = storage.get_json("shadows/exit_choice.json", store=store)
        self.assertEqual(saved, out)
        self.assertEqual((saved["as_of"], saved["days"], saved["choice"]["E02"], saved["choice"]["E05"]),
                         ("2026-12-11", 2, "X3", "X4"))

    def test_only_days_with_the_live_stop_floor_count(self):
        # 24 Dec review: X5 was chosen on shadow days with the setups' narrow stops; live trades use the cost floor.
        store = storage.Local(tempfile.mkdtemp())
        old = {"E09-X5": [{"r": 0.5}] * 40, "E09-X4": [{"r": 0.1}] * 40}
        storage.put_json("shadows/intraday/2026-12-24.json", {"day": "2026-12-24", "variants": {k: {"trades": v} for k, v in old.items()}},
                         store=store)
        new = {"E09-X5": [{"r": -0.2}] * 20, "E09-X4": [{"r": 0.3}] * 20}
        for d in ("2026-12-28", "2026-12-29"):
            storage.put_json(f"shadows/intraday/{d}.json", {"day": d, "stop_floor": True,
                                                            "variants": {k: {"trades": v} for k, v in new.items()}}, store=store)
        out = run.weekly_exit_choice(store, "2026-12-29")
        self.assertEqual((out["days"], out["choice"]["E09"]), (2, "X4"))

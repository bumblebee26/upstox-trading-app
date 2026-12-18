"""trader.engine end to end with fake Upstox, Telegram and council (no network, no Claude)."""
import tempfile
import unittest
from datetime import datetime, timedelta

from core import journal, storage
from trader import engine, telegram

DAY = "2026-12-14"


class Clock:
    def __init__(self, hh=10, mm=0):
        self.t = datetime(2026, 12, 14, hh, mm)

    def __call__(self):
        return self.t


def candle(ts, o, h, l, c, v=10000):
    return {"ts": f"{DAY}T{ts}:00+05:30", "open": o, "high": h, "low": l, "close": c, "volume": v}


class FakeUx:
    def __init__(self):
        self.price = {"NSE_EQ|ABC": 500.0, "NSE_INDEX|India VIX": 14.0}
        self.last_1m = {}

    def instruments(self):
        return {"eq": {"ABC": {"key": "NSE_EQ|ABC", "isin": "INEABC", "name": "ABC LIMITED"},
                       "XYZ": {"key": "NSE_EQ|XYZ", "isin": "INEXYZ", "name": "XYZ LIMITED"}},
                "index": {"India VIX": "NSE_INDEX|India VIX", "Nifty 50": "NSE_INDEX|Nifty 50",
                          "Nifty IT": "NSE_INDEX|Nifty IT", "Nifty 500": "NSE_INDEX|Nifty 500"}}

    def quotes(self, keys):
        return {k: {"instrument_token": k, "last_price": self.price.get(k, 500.0), "net_change": 5.0,
                    "ohlc": {"open": 495.0}, "volume": 10 ** 6, "average_price": 500.0,
                    "upper_circuit_limit": 600, "lower_circuit_limit": 400,
                    "depth": {"buy": [{"price": self.price.get(k, 500.0) - 0.05}],
                              "sell": [{"price": self.price.get(k, 500.0) + 0.05}]}} for k in keys}

    def intraday_candles(self, key, minutes=5):
        return self.last_1m.get(key) or [candle("09:15", 495, 501, 494, 500), candle("09:59", 499, 501, 498, 500)]

    def historical_candles(self, key, unit, interval, start, end):
        self.__dict__.setdefault("hist_calls", []).append((key, unit, start, end))
        if unit == "minutes":  # a full previous session, 09:15-15:29
            return [{"ts": f"{start.isoformat()}T{9 + (15 + i) // 60:02d}:{(15 + i) % 60:02d}:00+05:30", "open": 495,
                     "high": 496, "low": 494, "close": 495 + (i % 3) * 0.1, "volume": 5000} for i in range(375)]
        return [{"ts": f"2026-11-{d:02d}T00:00:00+05:30", "open": 490, "high": 500, "low": 480, "close": 495,
                 "volume": 2 * 10 ** 6} for d in range(1, 29)]

    def news(self, keys):
        return {}

    def holidays(self):
        return self.holiday_list if hasattr(self, "holiday_list") else []


class FakeTg:
    def __init__(self):
        self.sent, self.edits, self.updates, self.next_id, self.menus = [], [], [], 100, 0
        self.answers, self.buttons_set = [], []

    def set_commands(self):
        self.menus += 1

    def send(self, text, buttons=None, reply_to=None, now_ist=None):
        self.next_id += 1
        self.sent.append({"id": self.next_id, "text": text, "buttons": buttons})
        return self.next_id

    def edit(self, message_id, text, buttons=None):
        self.edits.append((message_id, text))

    def answer_button(self, callback_id, text=""):
        self.answers.append(text)

    def set_buttons(self, message_id, buttons):
        self.buttons_set.append((message_id, buttons))

    def poll(self, offset, wait=25):
        out, self.updates = self.updates, []
        return out, offset + len(out)


def fake_filings(symbol):
    return [{"when": "14 Dec 09:05", "what": "Press Release", "detail": "New order"}] if symbol == "ABC" else []


def council_fn(case, track):
    council_fn.cases.append(case)
    return {"yes_pct": 60.0, "members": {"skeptic": {"yes_pct": 50, "why": "-"}, "tape": {"yes_pct": 70, "why": "-"},
                                          "base_rate": {"yes_pct": 50.0, "n": 0}}, "for": 1, "against": 0, "seconds": 2.0}


council_fn.cases = []


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = storage.Local(self.dir)
        self.clock = Clock()
        self.ux, self.tg = FakeUx(), FakeTg()
        council_fn.cases.clear()
        self.e = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                               council_fn=council_fn, filings=fake_filings, charges=lambda key, qty, pool, side, price: 5.0,
                               sleep=lambda s: None, members={"ABC": {"industry": "Information Technology",
                                                                      "isin": "INEABC"}})
        self.e.start_day()

    def review(self, **kw):
        args = dict(symbol="ABC", side="BUY", setup="ORB long", entry=500.0, stop=495.0, target=510.0,
                    pros="broke the 15-minute high", cons="Nifty flat", agent_yes_pct=65, invalid_if="back under 497")
        args.update(kw)
        return self.e.review_trade(**args)

    def events(self, name):
        return [e for e in journal.read(DAY, base_dir=self.dir) if e["event"] == name]

    def test_blocked_by_the_gate_is_journaled_and_not_sent(self):
        r = self.review(stop=505.0)
        self.assertFalse(r["allowed"])
        self.assertEqual(len(self.events("blocked_by_risk_gate")), 1)
        self.assertEqual(self.tg.sent[1:], [])  # only the start-of-day message

    def test_review_then_place_fills_at_live_price_with_slippage(self):
        r = self.review()
        self.assertTrue(r["allowed"])
        self.assertNotIn("broke the 15-minute high", str(council_fn.cases[0].get("facts")))
        self.assertEqual(council_fn.cases[0]["facts"]["filings"][0]["what"], "Press Release")  # NSE filings, 2 days
        minutes = [c for c in self.ux.hist_calls if c[1] == "minutes"]       # yesterday's 1m: indicators warm at 09:15
        self.assertEqual(minutes[0][2], minutes[0][3])
        self.assertEqual(minutes[0][2].isoformat(), "2026-11-28")             # the last daily candle's day
        self.assertIsNotNone(council_fn.cases[0]["facts"]["tf"]["5m"]["ema20"])
        placed = self.e.place_trade(r["review_id"], why="council and tape agree")
        self.assertEqual(placed["status"], "placed")
        pos = self.e.state["positions"]["ABC"]
        # no 10:01 bar yet in the fake: the live ₹500 + half the ₹0.10 spread, then 0.05% slippage
        self.assertEqual((pos["fill_price"], pos["entry_charges"], pos["setup"]), (500.3, 5.0, "ORB long"))
        self.assertIn("🟢 BUY ABC · ORB long · council 60%", self.tg.sent[-1]["text"])
        fill = self.events("fill")[0]
        self.assertIn("facts", fill)
        self.assertEqual(fill["pool"], "intraday")
        self.assertIn("at", fill)  # IST fill time, replayed by the A01/A02 shadows

    def test_fills_at_the_next_1_minute_bars_open_plus_half_the_spread(self):
        # LinkedIn review (Dvir, Tushar): never fill at the price that triggered the decision
        r = self.review()
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:00", 499.9, 500.2, 499.8, 500.0), candle("10:01", 500.4, 500.6, 500.3, 500.5)]
        slept = []
        self.e.sleep = slept.append
        self.assertEqual(self.e.place_trade(r["review_id"], why="-")["status"], "placed")
        self.assertEqual(slept, [62.0])  # until 2 s after the 10:01 bar starts
        self.assertEqual(self.e.state["positions"]["ABC"]["fill_price"], 500.7)  # (500.40 + 0.05) x 1.0005
        fill = self.events("fill")[0]
        self.assertEqual((fill["decided_at"], fill["decided_price"], fill["fill_basis"]),
                         ("2026-12-14T10:00:00+05:30", 500.0, "next 1-minute bar's open"))
        self.assertEqual(fill["half_spread"], 0.05)

    def test_a_late_bar_is_read_after_it_finishes(self):
        # 3 Dec 2026: Upstox hadn't published the 10:31 bar 2 s into it, so the fill fell back to the live quote
        r = self.review()
        bars = [[candle("10:00", 499.9, 500.2, 499.8, 500.0)],
                [candle("10:00", 499.9, 500.2, 499.8, 500.0), candle("10:01", 500.4, 500.6, 500.3, 500.5)]]
        self.ux.intraday_candles = lambda key, minutes=5: bars.pop(0) if len(bars) > 1 else bars[0]
        slept = []
        self.e.sleep = slept.append
        self.assertEqual(self.e.place_trade(r["review_id"], why="-")["status"], "placed")
        self.assertEqual(slept, [62.0, 60.0])  # once into the bar, then once more after it has finished
        self.assertEqual(self.events("fill")[0]["fill_basis"], "next 1-minute bar's open")

    def test_a_next_bar_that_opens_too_far_from_the_entry_is_missed(self):
        r = self.review()
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:01", 502.0, 502.5, 501.8, 502.2)]  # 0.4% above the entry
        self.assertEqual(self.e.place_trade(r["review_id"], why="-")["status"], "missed")
        self.assertNotIn("ABC", self.e.state["positions"])

    def test_place_refused_if_price_ran_away(self):
        r = self.review()
        self.ux.price["NSE_EQ|ABC"] = 502.0  # 0.4% above the proposed entry
        self.assertEqual(self.e.place_trade(r["review_id"], why="-")["status"], "missed")
        self.assertNotIn("ABC", self.e.state["positions"])

    def test_skip_is_recorded(self):
        r = self.review()
        self.e.skip_trade(r["review_id"], why="council against")
        self.assertEqual(self.events("skipped")[0]["why"], "council against")

    def test_stop_can_tighten_never_widen(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        self.assertTrue(self.e.adjust_stop("ABC", 497.0, why="trail")["ok"])
        self.assertFalse(self.e.adjust_stop("ABC", 490.0, why="hope")["ok"])
        self.assertEqual(self.e.state["positions"]["ABC"]["stop"], 497.0)

    def test_monitor_fires_the_stop_and_the_ledger_reconciles(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:01", 498, 498.5, 494.0, 494.5)]
        self.e.monitor_once()
        self.assertNotIn("ABC", self.e.state["positions"])
        ex = self.events("exit")[0]
        self.assertEqual(ex["reason"], "stop")
        self.assertEqual(ex["at"], "2026-12-14T10:00:00")  # the trading time, like a fill's
        self.assertAlmostEqual(ex["net_rs"], round((494.75 - 500.3) * ex["qty"] - 10.0, 2))
        self.clock.t = self.clock.t.replace(hour=15, minute=16)  # the report waits for 15:15
        self.assertTrue(self.e.report()["reconciled"])

    def test_each_trade_records_who_took_how_long(self):
        self.clock.t = datetime(2026, 12, 14, 10, 0)
        self.e.get_facts("ABC")                          # the AI looks
        self.clock.t = datetime(2026, 12, 14, 10, 2)
        r = self.review()                                # ...decides after 2 minutes; the council answers in 2 s
        self.clock.t = datetime(2026, 12, 14, 10, 3)
        self.e.place_trade(r["review_id"], why="-")      # ...places a minute later (auto mode: no wait for you)
        self.clock.t = datetime(2026, 12, 14, 10, 40)
        self.e.exit_position("ABC", why="target reached")
        t = self.events("exit")[-1]["timeline"]
        self.assertEqual((t["ai_decide_s"], t["council_s"], t["approval"], t["approval_s"], t["placing_s"]),
                         (120, 2.0, "auto", 0, 60))
        self.assertEqual((t["hold_min"], t["total_min"]), (37, 40))
        self.assertIn("facts_s", t)
        self.assertEqual(self.events("fill")[-1]["timeline"]["placing_s"], 60)
        fill = self.events("fill")[-1]["price"]          # what entering late cost, as a share of the reviewed risk
        self.assertAlmostEqual(t["fill_cost_r"], round((fill - 500.0) / (500.0 - 495.0), 3))
        self.assertGreater(t["fill_cost_r"], 0)

    def test_a_pass_records_how_long_the_ai_spent_on_the_stock(self):
        self.clock.t = datetime(2026, 12, 14, 10, 0)
        self.e.get_facts("ABC")
        self.clock.t = datetime(2026, 12, 14, 10, 4)
        self.e.note_pass("ABC", "extended from the open")
        self.assertEqual(self.events("pass")[-1]["ai_spent_s"], 240)

    def test_a_pass_is_recorded_with_its_reason(self):
        out = self.e.note_pass("mazdock", "daily trend still down " + "x" * 400)
        self.assertEqual(out, {"status": "noted"})
        p = [e for e in journal.read(DAY, base_dir=self.dir) if e["event"] == "pass"][-1]
        self.assertEqual((p["symbol"], p["pool"]), ("MAZDOCK", "intraday"))
        self.assertLessEqual(len(p["reason"]), 300)
        self.assertIn("at", p)
        self.assertEqual(self.e.note_pass("ABC", " ")["status"], "refused")  # a pass needs a reason

    def test_heartbeat_every_few_minutes_while_guarding(self):
        self.e.monitor_once()
        self.assertEqual(engine.heartbeat_age_min(self.store, self.clock()), 0)
        self.clock.t = self.clock.t.replace(minute=2)
        self.e.monitor_once()
        self.assertEqual(engine.heartbeat_age_min(self.store, self.clock()), 2)  # not written again yet
        self.clock.t = self.clock.t.replace(minute=5)
        self.e.monitor_once()
        self.assertEqual(engine.heartbeat_age_min(self.store, self.clock()), 0)
        self.assertIsNone(engine.heartbeat_age_min(storage.Local(tempfile.mkdtemp()), self.clock()))

    def test_square_off_at_1515(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        self.clock.t = self.clock.t.replace(hour=15, minute=14)
        self.e.monitor_once()
        self.assertEqual(self.events("exit"), [])  # NSE trades to 15:30; Upstox squares off intraday at 15:20
        self.clock.t = self.clock.t.replace(hour=15, minute=15)
        self.e.monitor_once()
        self.assertEqual(self.events("exit")[0]["reason"], "square_off")

    def test_owner_commands_exit_pause_and_ratings(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        msg_id = self.e.state["positions"]["ABC"]["msg_id"]
        self.tg.updates = [{"kind": "reaction", "message_id": msg_id, "emoji": "👍"},
                           {"kind": "command", "text": "/pause"},
                           {"kind": "button", "id": "b1", "data": "exit:ABC"}]
        self.e.handle_updates()
        self.assertTrue(self.e.state["paused"])
        self.assertNotIn("ABC", self.e.state["positions"])
        self.assertEqual(self.events("rating")[0]["rating"], "up")

    def test_a_reaction_counts_the_next_day_within_24_hours(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        msg_id = self.e.state["positions"]["ABC"]["msg_id"]
        self.clock.t += timedelta(hours=20)
        self.e.start_day()  # a new day used to clear the message list
        self.tg.updates = [{"kind": "reaction", "message_id": msg_id, "emoji": "👎"}]
        self.e.handle_updates()
        self.clock.t += timedelta(hours=5)
        self.tg.updates = [{"kind": "reaction", "message_id": msg_id, "emoji": "👍"}]
        self.e.handle_updates()
        votes = [e["rating"] for d in (DAY, self.clock.t.date()) for e in journal.read(d, base_dir=self.dir) if e["event"] == "rating"]
        self.assertEqual(votes, ["down"])

    def test_the_track_record_notes_whether_the_target_was_reached(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        self.e.exit_position("ABC", why="-", price=511.0)  # target 510
        self.e.place_trade(self.review(symbol="ABC")["review_id"], why="-")
        self.e.exit_position("ABC", why="-", price=503.0)  # in profit, short of the target
        self.assertEqual([t["target"] for t in self.e.track], [True, False])
        self.assertEqual([t["won"] for t in self.e.track], [True, True])

    def test_facts_give_the_tightest_stop_with_low_costs(self):
        f = self.e.get_facts("ABC")
        self.assertIn("min_stop_pct", f["costs"])
        self.assertEqual(f["costs"]["max_cost_share_pct"], 20)

    def test_review_gives_the_win_rate_needed_to_break_even(self):
        r = self.review()  # 2R target
        self.assertGreater(r["cost_r"], 0)
        self.assertEqual(r["break_even_pct"], round(100 * (1 + r["cost_r"]) / (1 + 2.0), 1))
        self.assertEqual(r["take_from_pct"], round(r["break_even_pct"] + 5, 1))
        far = self.review(target=540.0)  # 8R: the bar counts at most 2.5R, so a far target can't lower it
        self.assertEqual(far["break_even_pct"], round(100 * (1 + far["cost_r"]) / (1 + 2.5), 1))

    def test_setup_names_come_from_the_playbook(self):
        self.assertEqual(engine.setup_name("  vwap RECLAIM "), "VWAP reclaim")
        self.assertEqual(engine.setup_name("Opening range breakout"), "Opening range breakout")
        self.assertIsNone(engine.setup_name("Breakout above 30-min range high (524.6) with volume"))
        playbook = open(".claude/skills/intraday-playbook/SKILL.md").read()
        from shadows import intraday as si
        for name in {n for pair in si.SETUP_NAMES.values() for n in pair}:  # the names signals carry
            self.assertIn(name, playbook)
            self.assertIn(name, engine.SETUPS)

    def test_help_lists_every_command_in_the_menu(self):
        for text in ("/help", "/start", "/nonsense"):
            self.tg.updates = [{"kind": "command", "text": text}]
            self.e.handle_updates()
            for name, _ in telegram.COMMANDS:
                self.assertIn(f"/{name}", self.tg.sent[-1]["text"], text)

    def test_human_mode_waits_for_yes(self):
        self.e.state["auto"] = False
        r = self.review()
        self.tg.updates = [{"kind": "button", "id": "b", "data": f"yes:{r['review_id']}"}]
        self.assertEqual(self.e.place_trade(r["review_id"], why="-")["status"], "placed")
        r2 = self.review(symbol="ABC")  # already held: blocked
        self.assertFalse(r2["allowed"])

    def test_human_mode_no_answer_means_no_trade(self):
        self.e.state["auto"] = False
        r = self.review()
        self.assertEqual(self.e.place_trade(r["review_id"], why="-", approval_wait_sec=0)["status"], "not approved")

    def test_a_review_is_placed_at_most_once(self):
        r = self.review()
        self.assertEqual(self.e.place_trade(r["review_id"], why="-")["status"], "placed")
        self.assertEqual(self.e.place_trade(r["review_id"], why="-")["status"], "unknown review")
        self.assertEqual(self.e.state["trades_today"], 1)

    def test_the_gate_runs_again_at_placing(self):
        self.e.members["XYZ"] = {"industry": "Information Technology", "isin": "INEXYZ"}
        first, second = self.review(), self.review(symbol="XYZ")  # same sector: each passes alone, not both
        self.assertEqual(self.e.place_trade(first["review_id"], why="-")["status"], "placed")
        out = self.e.place_trade(second["review_id"], why="-")
        self.assertEqual(out["status"], "blocked")
        self.assertIn("per sector", out["reason"])

    def test_pause_between_review_and_place_blocks(self):
        r = self.review()
        self.e.state["paused"] = True
        self.assertEqual(self.e.place_trade(r["review_id"], why="-")["status"], "blocked")

    def test_an_old_review_expires(self):
        r = self.review()
        self.clock.t = self.clock.t.replace(minute=11)
        self.assertEqual(self.e.place_trade(r["review_id"], why="-")["status"], "expired")

    def test_a_stop_touched_between_checks_still_fires(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:00", 500, 500.5, 499, 500), candle("10:01", 498, 498.5, 494.0, 497),
                                         candle("10:02", 497, 499, 496.5, 498.5)]  # touched at 10:01, recovered
        self.clock.t = self.clock.t.replace(minute=3)
        self.e.monitor_once()
        self.assertEqual(self.events("exit")[0]["reason"], "stop")

    def test_a_tightened_stop_never_judges_minutes_before_the_move(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:01", 503, 506, 502, 505)]  # low 502: fine under the old stop 495
        self.clock.t = self.clock.t.replace(minute=2)
        self.assertTrue(self.e.adjust_stop("ABC", 503.0, why="breakeven plus costs")["ok"])
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:01", 503, 506, 502, 505), candle("10:02", 505, 511, 504, 510),
                                         candle("10:03", 510, 511, 509, 510)]
        self.clock.t = self.clock.t.replace(minute=4)
        self.e.monitor_once()
        self.assertIn("ABC", self.e.state["positions"])

    def test_report_squares_off_anything_still_open(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        self.clock.t = self.clock.t.replace(hour=15, minute=16)
        out = self.e.report()
        self.assertEqual(self.e.state["positions"], {})
        self.assertTrue(out["reconciled"])

    def test_a_position_left_from_an_earlier_day_is_closed_at_the_next_start(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        self.clock.t = datetime(2026, 12, 15, 9, 0)  # the afternoon session never ran
        again = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                              council_fn=council_fn, filings=fake_filings, charges=lambda *a: 5.0, sleep=lambda s: None, members={})
        again.start_day()
        self.assertEqual(again.state["positions"], {})
        self.assertIn("carried", self.tg.sent[-2]["text"] + self.tg.sent[-1]["text"])

    def test_stale_prices_block_new_entries(self):
        self.clock.t = self.clock.t.replace(hour=10, minute=30)  # the last 1-minute candle is from 09:15
        r = self.review()
        self.assertFalse(r["allowed"])
        self.assertIn("stale", r["reason"])

    def test_circuit_breaker_at_12pct_below_the_peak(self):
        self.e.state["peak_balance"] = 50_000.0  # balance ₹40,000 is 20% below
        r = self.review()
        self.assertFalse(r["allowed"])
        self.assertIn("circuit breaker", r["reason"])

    def test_a_stock_failing_the_guardrails_is_not_tradable(self):
        self.ux.price["NSE_EQ|ABC"] = 40.0
        r = self.review(entry=40.0, stop=39.0, target=42.0)
        self.assertFalse(r["allowed"])
        self.assertIn("tradable", r["reason"])

    def test_started_after_the_close_means_no_session(self):
        self.clock.t = self.clock.t.replace(hour=21, minute=45)
        e = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                          council_fn=council_fn, filings=fake_filings, charges=lambda *a: 5.0, sleep=lambda s: None, members={})
        self.assertIn("closed", e.start_day()["holiday"])

    def test_nse_holiday_means_no_session(self):
        self.ux.holiday_list = [{"date": DAY, "description": "Some festival", "holiday_type": "TRADING_HOLIDAY",
                                 "closed_exchanges": ["NSE", "BSE"]}]
        e = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                          council_fn=council_fn, filings=fake_filings, charges=lambda *a: 5.0, sleep=lambda s: None, members={})
        self.assertEqual(e.start_day()["holiday"], "Some festival")
        self.assertIn("No session today: Some festival", self.tg.sent[-1]["text"])

    def test_restart_same_day_keeps_the_ledger(self):
        self.e.place_trade(self.review()["review_id"], why="-")
        again = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                              council_fn=council_fn, filings=fake_filings, charges=lambda *a: 5.0, sleep=lambda s: None, members={})
        again.start_day()
        self.assertIn("ABC", again.state["positions"])
        self.assertEqual(again.state["trades_today"], 1)

    def test_the_morning_line_is_sent_once_a_day(self):
        again = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                              council_fn=council_fn, filings=fake_filings, charges=lambda *a: 5.0, sleep=lambda s: None, members={})
        again.start_day()  # the afternoon session
        self.assertEqual(sum(m["text"].startswith("☀️") for m in self.tg.sent), 1)


if __name__ == "__main__":
    unittest.main()


def breakout_day():
    """ABC under yesterday's high (500) until 10:00, then a 5-minute bar closing at 503 on heavy volume."""
    out = [candle(f"{9 + (15 + i) // 60:02d}:{(15 + i) % 60:02d}", 498, 499, 497.5, 498.5) for i in range(45)]
    out += [candle(f"10:0{i}", 499 + i, 500 + i, 498.5 + i, 499.5 + i, v=60000) for i in range(5)]
    return out  # the 10:00-10:05 bar: low 498.5, close 503.5


class NewRulesTest(unittest.TestCase):
    """12 Dec rules: an opening list Claude picks from, code scans the core setups on it, Claude takes or vetoes
    each signal (a veto names a fact), and code runs the exit the shadows chose for the setup."""

    events = EngineTest.events

    def setUp(self):
        EngineTest.setUp(self)
        self.ux.fundamentals = lambda isin, kind: [{"name": "P/E", "company_value": "-4.0" if isin == "INEXYZ" else "22"}]

    def test_risk_is_half_a_percent(self):
        self.assertEqual(self.e.state["day_risk_pct"], 0.5)

    def test_the_list_drops_loss_makers_and_the_watchlist_takes_only_listed_stocks(self):
        self.e.members["XYZ"] = {"industry": "Information Technology", "isin": "INEXYZ"}
        rows = self.e.build_list()
        self.assertEqual([r["symbol"] for r in rows], ["ABC"])  # XYZ has a negative P/E
        self.assertEqual(self.e.set_watchlist({"XYZ": "news"})["status"], "refused")
        self.assertEqual(self.e.set_watchlist({"ABC": ""})["status"], "refused")
        self.assertEqual(self.e.set_watchlist({"ABC": "order win overnight"})["watchlist"], ["ABC"])

    def scan(self):
        self.e.build_list()
        self.e.set_watchlist({"ABC": "order win"})
        self.ux.last_1m["NSE_EQ|ABC"] = breakout_day()
        self.clock.t = datetime(2026, 12, 14, 10, 5, 3)
        return self.e.scan_setups()

    def test_scan_finds_the_previous_day_high_break_with_its_exit(self):
        sig = next(s for s in self.scan() if s["entry_rule"] == "E05")
        self.assertEqual((sig["setup"], sig["side"], sig["stop"], sig["exit_rule"]),
                         ("Previous day high break", "BUY", 498.5, "X4"))
        self.assertEqual(self.e.scan_setups(), [])  # the same bar is not signalled twice

    def test_take_places_with_the_chosen_exit_and_veto_needs_a_fact(self):
        sigs = self.scan()
        e05 = next(s for s in sigs if s["entry_rule"] == "E05")
        others = [s for s in sigs if s is not e05]
        self.ux.price["NSE_EQ|ABC"] = 503.5
        placed = self.e.take_signal(e05["signal_id"], why="fresh order news")
        self.assertEqual(placed["status"], "placed")
        p = self.e.state["positions"]["ABC"]
        self.assertEqual((p["exit_rule"], p["setup"]), ("X4", "Previous day high break"))
        self.assertAlmostEqual(p["target"], p["fill_price"] + 2 * (p["fill_price"] - p["stop"]), places=1)
        self.assertLessEqual(p["stop"], 498.5)  # the signal's stop, or the cost floor below it
        msg = next(m["text"] for m in self.tg.sent if m["text"].startswith("🟢 BUY ABC"))
        self.assertIn(f"🎯 ₹{p['target']:,.2f}", msg)  # the exit rule's target from the fill, not the signal's
        self.assertTrue(msg.endswith("Upstox ↗ https://upstox.com/stocks/abc-limited/INEABC"))  # isolation-ok: Upstox's site
        self.e.exit_position("ABC", why="test", reason="owner_exit")
        self.assertIn("\nUpstox ↗ https://upstox.com/stocks/abc-limited/INEABC", self.tg.sent[-1]["text"])  # isolation-ok
        self.assertEqual(self.e.take_signal(e05["signal_id"], why="again")["status"], "unknown signal")
        self.e._button({"id": "b1", "data": f"info:{e05['signal_id']}"})
        info = self.tg.sent[-1]["text"]
        self.assertIn("Exit: exit rule X4: stop to breakeven at +1R, target 2R", info)
        self.assertNotIn("➖", info)
        for s in others:
            self.assertEqual(self.e.veto_signal(s["signal_id"], fact="")["status"], "refused")
            self.assertEqual(self.e.veto_signal(s["signal_id"], fact="already holding ABC")["status"], "vetoed")
        self.assertEqual(len([e for e in self.events("skipped") if e.get("veto")]), len(others))
        self.assertEqual(len(self.events("review")), len(sigs))  # every signal is replayable like a review
        self.assertEqual(self.events("fill")[0]["review_id"], e05["signal_id"])

    def test_x4_moves_the_stop_to_breakeven_then_exits_there(self):
        e05 = next(s for s in self.scan() if s["entry_rule"] == "E05")
        self.ux.price["NSE_EQ|ABC"] = 503.5
        self.e.take_signal(e05["signal_id"], why="-")
        fill = self.e.state["positions"]["ABC"]["fill_price"]
        self.ux.last_1m["NSE_EQ|ABC"] = breakout_day() + [candle("10:06", 504, 513.5, 503.8, 513),
                                                          candle("10:07", 507, 507, 502, 503)]
        self.clock.t = datetime(2026, 12, 14, 10, 8, 5)
        self.e.monitor_once()
        self.assertNotIn("ABC", self.e.state["positions"])
        ex = self.events("exit")[-1]
        self.assertEqual(ex["reason"], "breakeven")
        self.assertAlmostEqual(ex["price"], fill, delta=0.6)


class RatingFeedbackTest(unittest.TestCase):
    """13 Dec: a 👍/👎 tap showed nothing, so it looked lost. It now pops "saved" and marks the chosen button."""
    events = EngineTest.events

    def setUp(self):
        EngineTest.setUp(self)

    def test_votes_close_24_hours_after_the_trade_message(self):
        sent = int(self.clock.t.replace(tzinfo=engine.IST).timestamp())  # Telegram gives the message time in Unix seconds
        self.clock.t += timedelta(hours=23)
        self.e._button({"id": "c1", "data": "rate:ABC-1:up", "message_id": 77, "buttons": [], "sent": sent})
        self.assertEqual(self.tg.answers[-1], "👍 saved")
        self.clock.t += timedelta(hours=2)  # 25 hours after
        self.e._button({"id": "c2", "data": "rate:ABC-1:down", "message_id": 77, "buttons": [], "sent": sent})
        self.assertEqual(self.tg.answers[-1], "Voting closed: it is open for 24 hours after the trade")
        votes = [e["rating"] for e in journal.read((self.clock.t - timedelta(hours=2)).date(), base_dir=self.dir) if e["event"] == "rating"]
        self.assertEqual(votes, ["up"])

    def test_a_rating_is_confirmed_and_marked(self):
        rows = [[("👍", "rate:ABC-1:up"), ("👎", "rate:ABC-1:down")], [("EXIT", "exit:ABC"), ("ℹ️ Full reasons", "info:ABC-1")]]
        self.e._button({"id": "c1", "data": "rate:ABC-1:down", "message_id": 77, "buttons": rows})
        self.assertEqual(self.events("rating")[0]["rating"], "down")
        self.assertEqual(self.tg.answers[-1], "👎 saved")
        self.assertEqual(self.tg.buttons_set[-1], (77, [[("👍", "rate:ABC-1:up"), ("✅ 👎", "rate:ABC-1:down")], rows[1]]))
        self.e._button({"id": "c2", "data": "rate:ABC-1:up", "message_id": 77, "buttons": self.tg.buttons_set[-1][1]})
        self.assertEqual(self.tg.buttons_set[-1][1][0], [("✅ 👍", "rate:ABC-1:up"), ("👎", "rate:ABC-1:down")])


class LessonsInSessionTest(unittest.TestCase):
    """The fortnightly lessons reach the session: start_day returns them, a signal lists those for its setup, and
    the owner lists and drops them on Telegram."""
    events = EngineTest.events

    def setUp(self):
        EngineTest.setUp(self)
        self.ux.fundamentals = lambda isin, kind: [{"name": "P/E", "company_value": "22"}]
        storage.put_json("lessons/intraday.json", {"pool": "intraday", "next_id": 3, "dropped": [], "lessons": [
            {"id": "I1", "setup": "Previous day high break", "when": "break after 14:00", "do": "veto",
             "evidence": {"n": 5, "avg_r": -0.8, "trades": []}, "expires": "2027-01-30"},
            {"id": "I2", "setup": "VWAP loss", "when": "short in an up market", "do": "veto",
             "evidence": {"n": 6, "avg_r": -1.0, "trades": []}, "expires": "2027-01-30"}]}, store=self.e.store)
        self.out = self.e.start_day()

    def test_start_day_and_signals_carry_the_lessons(self):
        self.assertEqual([x["id"] for x in self.out["lessons"]], ["I1", "I2"])
        sig = next(s for s in NewRulesTest.scan(self) if s["entry_rule"] == "E05")
        self.assertEqual([x["id"] for x in sig["lessons"]], ["I1"])

    def test_the_owner_lists_and_drops_lessons(self):
        self.e._command("/lessons")
        self.assertIn("I2 (intraday, VWAP loss): when short in an up market", self.tg.sent[-1]["text"])
        self.e._command("/drop I2")
        self.assertIn("Dropped I2", self.tg.sent[-1]["text"])


class StopFloorAndReportTest(unittest.TestCase):
    """14 Dec: 73 of 74 signals were refused as "too tight for the costs", and the session stopped at 14:55."""
    events = EngineTest.events

    def setUp(self):
        EngineTest.setUp(self)
        self.ux.fundamentals = lambda isin, kind: [{"name": "P/E", "company_value": "22"}]

    def test_a_stop_tighter_than_the_cost_floor_moves_out_to_it(self):
        from trader import risk
        self.assertEqual(risk.floor_stop(500.0, 499.0, "BUY", 0.6), 497.0)   # 0.2% -> 0.6%
        self.assertEqual(risk.floor_stop(500.0, 501.0, "SELL", 0.6), 503.0)
        self.assertEqual(risk.floor_stop(500.0, 490.0, "BUY", 0.6), 490.0)   # already wider: kept
        self.assertEqual(risk.floor_stop(500.0, 499.0, "BUY", None), 499.0)  # no floor found: the gate decides

    def test_take_signal_uses_the_floor_and_records_it(self):
        sig = next(s for s in NewRulesTest.scan(self) if s["entry_rule"] == "E05")  # stop 498.5, 1% from 503.5
        facts = self.e.get_facts
        self.e.get_facts = lambda sym, quote=None: dict(facts(sym, quote=quote), costs={"min_stop_pct": 2.0})
        self.ux.price["NSE_EQ|ABC"] = 503.5
        self.assertEqual(self.e.take_signal(sig["signal_id"], why="-")["status"], "placed")
        self.assertEqual(self.e.state["positions"]["ABC"]["stop"], 493.43)  # 2% below the signal's close
        self.assertEqual(self.events("stop_floor")[0]["signal_stop"], 498.5)

    def test_the_day_report_waits_for_the_1515_close(self):
        self.clock.t = datetime(2026, 12, 14, 14, 55)
        self.e.sleep = lambda s: setattr(self.clock, "t", self.clock.t + timedelta(seconds=max(s, 1) * 60))
        self.e.report()
        self.assertGreaterEqual((self.clock.t.hour, self.clock.t.minute), (15, 15))
        self.assertTrue(self.tg.sent[-1]["text"].startswith("📒 Day report"))

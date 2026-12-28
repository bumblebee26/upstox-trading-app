"""trader.engine end to end with fake Upstox and Telegram (no network, no Claude)."""
import tempfile
import unittest
from unittest import mock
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


def take(e, symbol="ABC", stop=490.0, entry=500.0, side="BUY", why="-"):
    """A setup's signal (as scan_setups leaves it), taken by the AI. The stop is wider than the cost floor (about 1.4%)."""
    sid = f"{symbol}-E05-{e.now():%H%M%S}"
    e.state["signals"][sid] = {"signal_id": sid, "symbol": symbol, "side": side, "entry_rule": "E05",
                               "setup": "Previous day high break", "entry": entry, "stop": stop, "exit_rule": "X4",
                               "at": e.now().isoformat(timespec="seconds"), "watch_reason": "order win"}
    return e.take_signal(sid, why)


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = storage.Local(self.dir)
        self.clock = Clock()
        self.ux, self.tg = FakeUx(), FakeTg()
        self.e = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                               filings=fake_filings, charges=lambda key, qty, pool, side, price: 5.0,
                               sleep=lambda s: None, members={"ABC": {"industry": "Information Technology",
                                                                      "isin": "INEABC"}})
        self.e.start_day()

    def events(self, name):
        return [e for e in journal.read(DAY, base_dir=self.dir) if e["event"] == name]

    def test_a_paused_pool_blocks_and_journals_a_signal_and_sends_nothing(self):
        self.e.state["paused"] = True
        self.assertEqual(take(self.e)["status"], "blocked")
        self.assertEqual(len(self.events("blocked_by_risk_gate")), 1)
        self.assertEqual(self.tg.sent[1:], [])  # only the start-of-day message

    def test_a_taken_signal_fills_at_the_live_price_with_slippage(self):
        self.assertEqual(take(self.e)["status"], "placed")
        minutes = [c for c in self.ux.hist_calls if c[1] == "minutes"]       # yesterday's 1m: indicators warm at 09:15
        self.assertEqual(minutes[0][2], minutes[0][3])
        self.assertEqual(minutes[0][2].isoformat(), "2026-11-28")             # the last daily candle's day
        pos = self.e.state["positions"]["ABC"]
        # no 10:01 bar yet in the fake: the live ₹500 + half the ₹0.10 spread, then 0.05% slippage
        self.assertEqual((pos["fill_price"], pos["entry_charges"], pos["setup"]), (500.3, 5.0, "Previous day high break"))
        self.assertIn("🟢 BUY ABC · Previous day high break", self.tg.sent[-1]["text"])
        fill = self.events("fill")[0]
        self.assertEqual(fill["facts"]["filings"][0]["what"], "Press Release")  # NSE filings, 2 days
        self.assertIsNotNone(fill["facts"]["tf"]["5m"]["ema20"])
        self.assertEqual(fill["pool"], "intraday")
        self.assertIn("at", fill)  # IST fill time, replayed by the A01/A02 shadows

    def test_fills_at_the_next_1_minute_bars_open_plus_half_the_spread(self):
        # LinkedIn review (Dvir, Tushar): never fill at the price that triggered the decision
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:00", 499.9, 500.2, 499.8, 500.0), candle("10:01", 500.4, 500.6, 500.3, 500.5)]
        slept = []
        self.e.sleep = slept.append
        self.assertEqual(take(self.e)["status"], "placed")
        self.assertEqual(slept, [62.0])  # until 2 s after the 10:01 bar starts
        self.assertEqual(self.e.state["positions"]["ABC"]["fill_price"], 500.7)  # (500.40 + 0.05) x 1.0005
        fill = self.events("fill")[0]
        self.assertEqual((fill["decided_at"], fill["decided_price"], fill["fill_basis"]),
                         ("2026-12-14T10:00:00+05:30", 500.0, "next 1-minute bar's open"))
        self.assertEqual(fill["half_spread"], 0.05)

    def test_a_late_bar_is_read_after_it_finishes(self):
        # 3 Dec 2026: Upstox hadn't published the 10:31 bar 2 s into it, so the fill fell back to the live quote
        bars = [[candle("10:00", 499.9, 500.2, 499.8, 500.0)],
                [candle("10:00", 499.9, 500.2, 499.8, 500.0), candle("10:01", 500.4, 500.6, 500.3, 500.5)]]
        slept = []
        self.ux.intraday_candles = lambda key, minutes=5: bars[len(slept) > 1]  # the bar shows only after a second wait
        self.e.sleep = slept.append
        self.assertEqual(take(self.e)["status"], "placed")
        self.assertEqual(slept, [62.0, 60.0])  # once into the bar, then once more after it has finished
        self.assertEqual(self.events("fill")[0]["fill_basis"], "next 1-minute bar's open")

    def test_a_next_bar_that_opens_too_far_from_the_entry_is_missed(self):
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:01", 502.0, 502.5, 501.8, 502.2)]  # 0.4% above the entry
        self.assertEqual(take(self.e)["status"], "missed")
        self.assertNotIn("ABC", self.e.state["positions"])

    def test_place_refused_if_price_ran_away(self):
        self.ux.price["NSE_EQ|ABC"] = 502.0  # 0.4% above the proposed entry
        self.assertEqual(take(self.e)["status"], "missed")
        self.assertNotIn("ABC", self.e.state["positions"])

    def test_stop_can_tighten_never_widen(self):
        take(self.e)
        self.assertTrue(self.e.adjust_stop("ABC", 497.0, why="trail")["ok"])
        self.assertFalse(self.e.adjust_stop("ABC", 485.0, why="hope")["ok"])
        self.assertEqual(self.e.state["positions"]["ABC"]["stop"], 497.0)

    def test_monitor_fires_the_stop_and_the_ledger_reconciles(self):
        take(self.e)
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:01", 493, 493.5, 489.0, 489.5)]
        self.e.monitor_once()
        self.assertNotIn("ABC", self.e.state["positions"])
        ex = self.events("exit")[0]
        self.assertEqual(ex["reason"], "stop")
        self.assertEqual(ex["at"], "2026-12-14T10:00:00")  # the trading time, like a fill's
        self.assertAlmostEqual(ex["net_rs"], round((489.76 - 500.3) * ex["qty"] - 10.0, 2))
        self.clock.t = self.clock.t.replace(hour=15, minute=16)  # the report waits for 15:15
        self.assertTrue(self.e.report()["reconciled"])

    def test_each_trade_records_how_long_each_step_took(self):
        take(self.e)
        self.clock.t = datetime(2026, 12, 14, 10, 40)
        self.e.exit_position("ABC", why="target reached")
        t = self.events("exit")[-1]["timeline"]
        self.assertEqual((t["approval"], t["approval_s"], t["placing_s"], t["hold_min"]), ("auto", 0, 0, 40))
        fill = self.events("fill")[-1]["price"]          # what entering late cost, as a share of the signal's risk
        self.assertAlmostEqual(t["fill_cost_r"], round((fill - 500.0) / (500.0 - 490.0), 3))
        self.assertGreater(t["fill_cost_r"], 0)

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
        take(self.e)
        self.clock.t = self.clock.t.replace(hour=15, minute=14)
        self.e.monitor_once()
        self.assertEqual(self.events("exit"), [])  # NSE trades to 15:30; Upstox squares off intraday at 15:20
        self.clock.t = self.clock.t.replace(hour=15, minute=15)
        self.e.monitor_once()
        self.assertEqual(self.events("exit")[0]["reason"], "square_off")

    def test_owner_commands_exit_pause_and_ratings(self):
        take(self.e)
        msg_id = self.e.state["positions"]["ABC"]["msg_id"]
        self.tg.updates = [{"kind": "reaction", "message_id": msg_id, "emoji": "👍"},
                           {"kind": "command", "text": "/pause"},
                           {"kind": "button", "id": "b1", "data": "exit:ABC"}]
        self.e.handle_updates()
        self.assertTrue(self.e.state["paused"])
        self.assertNotIn("ABC", self.e.state["positions"])
        self.assertEqual(self.events("rating")[0]["rating"], "up")

    def test_a_reaction_counts_the_next_day_within_24_hours(self):
        take(self.e)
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

    def test_facts_give_the_tightest_stop_with_low_costs(self):
        f = self.e.get_facts("ABC")
        self.assertIn("min_stop_pct", f["costs"])
        self.assertEqual(f["costs"]["max_cost_share_pct"], 20)

    def test_the_setup_names_signals_carry_are_in_the_playbook(self):
        playbook = open(".claude/skills/intraday-playbook/SKILL.md").read()
        from shadows import intraday as si
        for name in {n for pair in si.SETUP_NAMES.values() for n in pair}:
            self.assertIn(name, playbook)

    def test_help_lists_every_command_in_the_menu(self):
        for text in ("/help", "/start", "/nonsense"):
            self.tg.updates = [{"kind": "command", "text": text}]
            self.e.handle_updates()
            for name, _ in telegram.COMMANDS:
                self.assertIn(f"/{name}", self.tg.sent[-1]["text"], text)

    def test_human_mode_waits_for_yes(self):
        self.e.state["auto"] = False
        self.tg.updates = [{"kind": "button", "id": "b", "data": "yes:ABC-E05-100000"}]
        self.assertEqual(take(self.e)["status"], "placed")
        self.assertEqual(take(self.e)["status"], "blocked")  # already held

    def test_human_mode_no_answer_means_no_trade(self):
        self.e.state["auto"] = False
        with mock.patch.object(engine, "APPROVAL_WAIT_SEC", 0):
            self.assertEqual(take(self.e)["status"], "not approved")

    def test_a_signal_is_placed_at_most_once(self):
        self.assertEqual(take(self.e)["status"], "placed")
        self.assertEqual(self.e.take_signal("ABC-E05-100000", why="-")["status"], "unknown signal")
        self.assertEqual(self.e.state["trades_today"], 1)

    def test_one_position_per_sector(self):
        self.e.members["XYZ"] = {"industry": "Information Technology", "isin": "INEXYZ"}
        self.assertEqual(take(self.e)["status"], "placed")
        out = take(self.e, symbol="XYZ")
        self.assertEqual(out["status"], "blocked")
        self.assertIn("per sector", out["reason"])

    def test_the_gate_runs_again_at_placing(self):
        self.e.state["auto"] = False  # you pause the pool while a trade waits for your YES
        self.tg.updates = [{"kind": "command", "text": "/pause"}, {"kind": "button", "id": "b", "data": "yes:ABC-E05-100000"}]
        self.assertEqual(take(self.e)["status"], "blocked")
        self.assertEqual(self.events("blocked_by_risk_gate")[0]["at"], "place")

    def test_an_old_signal_expires(self):
        self.e.state["signals"]["S1"] = {"symbol": "ABC", "at": "2026-12-14T09:54:00"}
        self.assertEqual(self.e.take_signal("S1", why="-")["status"], "expired")

    def test_a_stop_touched_between_checks_still_fires(self):
        take(self.e)
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:00", 500, 500.5, 499, 500), candle("10:01", 493, 493.5, 489.0, 492),
                                         candle("10:02", 492, 494, 491.5, 493.5)]  # touched at 10:01, recovered
        self.clock.t = self.clock.t.replace(minute=3)
        self.e.monitor_once()
        self.assertEqual(self.events("exit")[0]["reason"], "stop")

    def test_a_tightened_stop_never_judges_minutes_before_the_move(self):
        take(self.e)
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:01", 503, 506, 502, 505)]  # low 502: fine under the old stop 490
        self.clock.t = self.clock.t.replace(minute=2)
        self.assertTrue(self.e.adjust_stop("ABC", 503.0, why="breakeven plus costs")["ok"])
        self.ux.last_1m["NSE_EQ|ABC"] = [candle("10:01", 503, 506, 502, 505), candle("10:02", 505, 511, 504, 510),
                                         candle("10:03", 510, 511, 509, 510)]
        self.clock.t = self.clock.t.replace(minute=4)
        self.e.monitor_once()
        self.assertIn("ABC", self.e.state["positions"])

    def test_report_squares_off_anything_still_open(self):
        take(self.e)
        self.clock.t = self.clock.t.replace(hour=15, minute=16)
        out = self.e.report()
        self.assertEqual(self.e.state["positions"], {})
        self.assertTrue(out["reconciled"])

    def test_a_position_left_from_an_earlier_day_is_closed_at_the_next_start(self):
        take(self.e)
        self.clock.t = datetime(2026, 12, 15, 9, 0)  # the afternoon session never ran
        again = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                              filings=fake_filings, charges=lambda *a: 5.0, sleep=lambda s: None, members={})
        again.start_day()
        self.assertEqual(again.state["positions"], {})
        self.assertIn("carried", self.tg.sent[-2]["text"] + self.tg.sent[-1]["text"])

    def test_stale_prices_block_new_entries(self):
        old, quotes = datetime(2026, 12, 14, 9, 40, tzinfo=engine.IST), self.ux.quotes  # the last trade: 20 minutes ago
        self.ux.quotes = lambda keys: {k: dict(q, last_trade_time=str(int(old.timestamp() * 1000))) for k, q in quotes(keys).items()}
        out = take(self.e)
        self.assertEqual(out["status"], "blocked")
        self.assertIn("stale", out["reason"])

    def test_circuit_breaker_at_12pct_below_the_peak(self):
        self.e.state["peak_balance"] = 50_000.0  # balance ₹40,000 is 20% below
        out = take(self.e)
        self.assertEqual(out["status"], "blocked")
        self.assertIn("circuit breaker", out["reason"])

    def test_a_stock_failing_the_guardrails_is_not_tradable(self):
        self.ux.price["NSE_EQ|ABC"] = 40.0
        out = take(self.e, entry=40.0, stop=39.0)
        self.assertEqual(out["status"], "blocked")
        self.assertIn("tradable", out["reason"])

    def test_started_after_the_close_means_no_session(self):
        self.clock.t = self.clock.t.replace(hour=21, minute=45)
        e = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                          filings=fake_filings, charges=lambda *a: 5.0, sleep=lambda s: None, members={})
        self.assertIn("closed", e.start_day()["holiday"])

    def test_nse_holiday_means_no_session(self):
        self.ux.holiday_list = [{"date": DAY, "description": "Some festival", "holiday_type": "TRADING_HOLIDAY",
                                 "closed_exchanges": ["NSE", "BSE"]}]
        e = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                          filings=fake_filings, charges=lambda *a: 5.0, sleep=lambda s: None, members={})
        self.assertEqual(e.start_day()["holiday"], "Some festival")
        self.assertIn("No session today: Some festival", self.tg.sent[-1]["text"])

    def test_restart_same_day_keeps_the_ledger(self):
        take(self.e)
        again = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                              filings=fake_filings, charges=lambda *a: 5.0, sleep=lambda s: None, members={})
        again.start_day()
        self.assertIn("ABC", again.state["positions"])
        self.assertEqual(again.state["trades_today"], 1)

    def test_the_morning_line_is_sent_once_a_day(self):
        again = engine.Engine(store=self.store, data_dir=self.dir, now=self.clock, ux=self.ux, tg=self.tg,
                              filings=fake_filings, charges=lambda *a: 5.0, sleep=lambda s: None, members={})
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

    def test_results_and_big_deals_reach_the_list_and_the_signals(self):
        storage.put_json("nse/2026-12-11/calendar.json", [
            {"symbol": "ABC", "purpose": "Financial Results", "day": DAY}], store=self.store)
        self.assertEqual(self.scan()[0]["notes"], ["results due today"])
        self.assertEqual(self.events("list")[0]["rows"][0]["notes"], ["results due today"])
        self.assertEqual(self.events("review")[0]["notes"], ["results due today"])

    def test_broken_notes_never_stop_the_session(self):
        with mock.patch("trader.brief.today_notes", side_effect=RuntimeError("S3 said no")):
            self.assertEqual(self.scan()[0]["notes"], [])

    def test_take_places_with_the_chosen_exit_and_veto_needs_a_fact(self):
        sigs = self.scan()
        e05 = next(s for s in sigs if s["entry_rule"] == "E05")
        others = [s for s in sigs if s is not e05]
        self.ux.price["NSE_EQ|ABC"] = 503.5
        self.assertIn(str(DAY).replace("-", ""), e05["signal_id"])  # the same minute on another day gets another id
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
        self.e._command("/drop")  # alone: the list, with a link beside each
        self.assertIn("/drop_I2", self.tg.sent[-1]["text"])
        self.e._command("/drop_I2")
        self.assertIn("Dropped I2", self.tg.sent[-1]["text"])
        self.e._command("/drop l1")
        self.assertIn("Dropped I1", self.tg.sent[-1]["text"])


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

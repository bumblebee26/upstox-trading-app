"""trader.lessons: the fortnightly lessons from the pools' own trades, with their guards."""
import json
import tempfile
import unittest
from datetime import date

from core import journal, storage
from trader import lessons

SAT = date(2026, 12, 26)


def intraday_day(store, base, day, n_losses, n_vetoes=0, veto_fact="", would_have=1.0, spread=True):
    for i in range(n_losses):
        rid = f"ABC{i}-{day}"
        common = dict(base_dir=base, mirror=store)
        journal.append(day, "review", review_id=rid, symbol="ABC", side="SELL", setup="VWAP loss", entry=100.0,
                       stop=101.0, at=f"{day}T10:05:00", exit_rule="X4", **common)
        journal.append(day, "fill", review_id=rid, symbol="ABC", qty=100, price=100.0, **common)
        journal.append(day, "exit", review_id=rid, symbol="ABC", net_rs=-100.0, reason="stop", **common)
    for i in range(n_vetoes):
        rid = f"V{i}-{day}"
        journal.append(day, "review", review_id=rid, symbol=f"XYZ{i if spread else ''}", side="BUY", setup="VWAP reclaim", entry=50.0,
                       stop=49.0, at=f"{day}T11:00:00", base_dir=base, mirror=store)
        journal.append(day, "skipped", review_id=rid, symbol=f"XYZ{i if spread else ''}", why=veto_fact, veto=True, base_dir=base, mirror=store)
        journal.append(day, "skip_outcome", review_id=rid, r=would_have, r_before_costs=would_have, base_dir=base, mirror=store)


class Tg:
    def __init__(self):
        self.sent = []

    def send(self, text, **kw):
        self.sent.append(text)


class LessonsTest(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.store = storage.Local(tempfile.mkdtemp())
        self.tg = Tg()

    def run_with(self, proposals, today=SAT, force=False):
        def runner(prompt, timeout, model):
            self.prompt = prompt
            return json.dumps({"lessons": proposals})
        return lessons.run(store=self.store, base_dir=self.base, today=today, runner=runner, tg=self.tg, force=force)

    def test_a_stocks_repeated_vetoes_in_a_day_count_once(self):
        for day in ("2026-12-21", "2026-12-22"):
            intraday_day(self.store, self.base, day, 0, n_vetoes=6, veto_fact="I1: weak", spread=False)
        cs = lessons.cases("intraday", self.store, self.base, ["2026-12-21", "2026-12-22"])
        self.assertEqual(len(cs), 12)
        self.assertEqual([c["id"] for c in lessons.with_result(cs)], ["V0-2026-12-21", "V0-2026-12-22"])
        self.assertEqual(lessons.score({"id": "I1"}, cs), {"vetoes": 2, "would_have_r": 2.0})
        other_side = dict(cs[0], id="S", side="SELL")
        self.assertEqual(len(lessons.once(cs + [other_side])), 3)
        self.assertEqual(len(lessons.once([dict(c, kind="trade") for c in cs])), 12)  # real trades all count

    def test_one_stocks_vetoes_cannot_make_a_lesson(self):
        intraday_day(self.store, self.base, "2026-12-21", 0, n_vetoes=6, spread=False)
        self.run_with([{"setup": None, "when": "price is weak", "do": "demand more",
                        "trades": [f"V{i}-2026-12-21" for i in range(6)]}])
        self.assertEqual(lessons.load("intraday", self.store)["lessons"], [])

    def test_runs_every_other_saturday_from_26_dec(self):
        self.assertFalse(lessons.due(date(2026, 12, 19), None))   # before the first run
        self.assertFalse(lessons.due(date(2026, 12, 28), None))   # a Monday
        self.assertTrue(lessons.due(SAT, None))
        self.assertFalse(lessons.due(date(2027, 1, 2), "2026-12-26"))
        self.assertTrue(lessons.due(date(2027, 1, 9), "2026-12-26"))

    def test_a_lesson_needs_five_trades_and_gets_an_id_evidence_and_an_end_date(self):
        intraday_day(self.store, self.base, "2026-12-22", 5)
        ids = [f"ABC{i}-2026-12-22" for i in range(5)]
        out = self.run_with([{"setup": "VWAP loss", "when": "VWAP loss short before 10:30", "do": "veto", "trades": ids},
                             {"setup": None, "when": "thin story", "do": "veto", "trades": ids[:3]}])
        self.assertEqual(out["intraday"]["lessons"], ["I1"])
        saved = lessons.load("intraday", self.store)["lessons"][0]
        self.assertEqual((saved["evidence"]["n"], saved["evidence"]["avg_r"], saved["expires"]), (5, -1.0, "2027-02-06"))
        self.assertIn("ABC0-2026-12-22", self.prompt)
        self.assertIn("I1: when VWAP loss short before 10:30", self.tg.sent[-1])
        self.assertEqual([x["id"] for x in lessons.for_setup(lessons.active("intraday", self.store, SAT), "VWAP loss")], ["I1"])
        self.assertEqual(lessons.for_setup(lessons.active("intraday", self.store, SAT), "VWAP reclaim"), [])

    def test_results_are_measured_on_the_stop_the_trade_really_had(self):
        # 25 Dec: on the setups' narrow stops WAAREEENER (23 Dec) read as -19.7R and CMPDI (17 Dec) as +47R.
        day, common = "2026-12-23", dict(base_dir=self.base, mirror=self.store)
        journal.append(day, "review", review_id="W", symbol="W", side="SELL", setup="First pullback", entry=100.0,
                       stop=100.1, at=f"{day}T11:25:00", exit_rule="X5", **common)
        journal.append(day, "stop_floor", review_id="W", symbol="W", signal_stop=100.1, stop=102.0, **common)
        journal.append(day, "fill", review_id="W", symbol="W", qty=100, price=100.0, **common)
        journal.append(day, "exit", review_id="W", symbol="W", net_rs=-50.0, reason="time", **common)
        # A veto replayed before 25 Dec was judged on the narrow stop, before costs: its result is left out.
        journal.append(day, "review", review_id="V", symbol="V", side="BUY", setup="First pullback", entry=50.0,
                       stop=49.9, at=f"{day}T11:30:00", **common)
        journal.append(day, "skipped", review_id="V", symbol="V", why="chasing", veto=True, **common)
        journal.append(day, "skip_outcome", review_id="V", r=-9.0, **common)
        got = {c["id"]: c for c in lessons.cases("intraday", self.store, self.base, [day])}
        self.assertEqual(got["W"]["r"], -0.25)
        self.assertIsNone(got["V"]["would_have_r"])

    def test_only_cases_with_a_result_are_shown_or_count_as_evidence(self):
        intraday_day(self.store, self.base, "2026-12-22", 1)
        for i in range(5):  # vetoes with no replay on the live stop
            rid = f"U{i}"
            journal.append("2026-12-22", "review", review_id=rid, symbol="U", base_dir=self.base, mirror=self.store)
            journal.append("2026-12-22", "skipped", review_id=rid, symbol="U", why="late", veto=True, base_dir=self.base, mirror=self.store)
        out = self.run_with([{"setup": None, "when": "late", "do": "veto", "trades": [f"U{i}" for i in range(5)]}])
        self.assertEqual(out["intraday"]["lessons"], [])
        self.assertIn("ABC0-2026-12-22", self.prompt)
        self.assertNotIn('"U0"', self.prompt)
        self.assertIn("intraday: 6 cases, 1 counted", self.tg.sent[-1])

    def test_a_lesson_whose_vetoes_keep_stopping_winners_is_dropped(self):
        intraday_day(self.store, self.base, "2026-12-22", 5)
        ids = [f"ABC{i}-2026-12-22" for i in range(5)]
        self.run_with([{"setup": None, "when": "late entries", "do": "veto", "trades": ids}])
        intraday_day(self.store, self.base, "2027-01-05", 0, n_vetoes=3, veto_fact="I1: late entry", would_have=1.2)
        out = self.run_with([], today=date(2027, 1, 9))
        self.assertEqual(out["intraday"]["lessons"], [])
        self.assertIn("dropped I1: its vetoes would have made +3.6R", out["intraday"]["notes"])

    def test_lessons_expire_after_six_weeks_unless_found_again(self):
        intraday_day(self.store, self.base, "2026-12-22", 5)
        self.run_with([{"setup": None, "when": "late entries", "do": "veto",
                        "trades": [f"ABC{i}-2026-12-22" for i in range(5)]}])
        self.assertEqual(lessons.active("intraday", self.store, date(2027, 2, 7)), [])

    def test_the_owner_drops_a_lesson(self):
        intraday_day(self.store, self.base, "2026-12-22", 5)
        self.run_with([{"setup": None, "when": "late entries", "do": "veto",
                        "trades": [f"ABC{i}-2026-12-22" for i in range(5)]}])
        self.assertIn("/drop_I1", lessons.listing(self.store, SAT))  # a tap sends it: no typing
        self.assertIn("Dropped I1", lessons.drop("l1", self.store))   # 26 Dec: a small L looks like a capital I
        self.assertEqual(lessons.active("intraday", self.store, SAT), [])
        self.assertEqual(lessons.drop("S9", self.store), "No lesson S9.")
        self.assertEqual(lessons.listing(self.store, SAT), "📚 No lessons in force.")

    def test_a_veto_on_the_clock_alone_is_not_kept(self):
        # 26 Dec: "veto 11:10 to 11:14" came from 8 trades; entry times are tested by the O4 shadows instead
        intraday_day(self.store, self.base, "2026-12-22", 5)
        ids = [f"ABC{i}-2026-12-22" for i in range(5)]
        out = self.run_with([{"setup": None, "when": "side is BUY and the signal time is from 12:00 to 12:59", "do": "Veto: all lost", "trades": ids},
                             {"setup": None, "when": "after 12:30 with price more than 2 ATR from VWAP", "do": "veto", "trades": ids},
                             {"setup": None, "when": "signal time 12:30 or later", "do": "Demand more than VWAP", "trades": ids}])
        self.assertEqual([x["when"][:5] for x in lessons.load("intraday", self.store)["lessons"]], ["after", "signa"])
        self.assertIn("clock time alone", out["intraday"]["notes"][0])

    def test_pool_trades_carry_their_facts_and_result(self):
        common = dict(base_dir=self.base, mirror=self.store, name="swing")
        journal.append("2026-12-15", "fill", symbol="HAL", qty=3, price=4400.0, stop=4200.0, fundamental="ROE 26%",
                       news="order", why="-", **common)
        journal.append("2026-12-18", "exit", symbol="HAL", net_rs=-600.0, reason="stop", **common)
        cs = lessons.cases("swing", self.store, self.base, ["2026-12-15", "2026-12-18"])
        self.assertEqual((cs[0]["r"], cs[0]["fundamental"], cs[0]["bought"]), (-1.0, "ROE 26%", "2026-12-15"))

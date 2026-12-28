"""app/index.html: which shadows the real-vs-shadows chart shows, and which line the chart pointer reads (22 Dec),
and the holiday card's words (25 Dec), run in Node. Skipped where Node isn't installed."""
import json
import os
import re
import shutil
import subprocess
import unittest

PAGE = os.path.join(os.path.dirname(__file__), "..", "app", "index.html")


def run(name, *args, uses=()):
    src = open(PAGE).read()
    fn = "".join(re.search(rf"function {n}\(.*?\n}}\n", src, re.S).group(0) for n in (*uses, name))
    js = f"{fn}\nconsole.log(JSON.stringify({name}(...{json.dumps(list(args))})));"
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(shutil.which("node"), "needs Node")
class PickTest(unittest.TestCase):
    ranked = [f"S{i:02}" for i in range(1, 15)]  # best total first

    def test_by_default_the_best_totals_fill_the_free_slots(self):
        self.assertEqual(run("pickLines", self.ranked, None, 9), self.ranked[:9])   # intraday: Real + 9
        self.assertEqual(run("pickLines", self.ranked, None, 8), self.ranked[:8])   # swing: Real + NIFTYBEES + 8

    def test_the_owners_picks_stay_and_gone_shadows_drop_out(self):
        self.assertEqual(run("pickLines", self.ranked, ["S14", "X99", "S03"], 9), ["S14", "S03"])
        self.assertEqual(run("pickLines", self.ranked, [], 9), [])  # nothing ticked: Real alone

    def test_a_tick_adds_or_removes_and_an_eleventh_line_is_refused(self):
        self.assertEqual(run("togglePick", ["S01", "S02"], "S02", 9), {"list": ["S01"], "full": False})
        self.assertEqual(run("togglePick", ["S01"], "S05", 9), {"list": ["S01", "S05"], "full": False})
        nine = self.ranked[:9]
        self.assertEqual(run("togglePick", nine, "S12", 9), {"list": nine, "full": True})


@unittest.skipUnless(shutil.which("node"), "needs Node")
class HolidayTest(unittest.TestCase):
    days = [{"day": "2026-03-31", "name": "Mahavir Jayanti"}, {"day": "2026-04-01", "name": "Bank holiday"},
            {"day": "2026-04-03", "name": "Good Friday"}, {"day": "2026-12-25", "name": "Christmas"}]

    def test_a_festival_before_a_weekend(self):
        self.assertEqual(run("holidayText", "2026-12-25", self.days), {
            "title": "Happy Christmas!", "name": "Christmas", "opens": "2026-12-28"})

    def test_a_plain_title_and_back_to_back_holidays(self):
        self.assertEqual(run("holidayText", "2026-04-03", self.days)["title"], "Market holiday: Good Friday")
        self.assertEqual(run("holidayText", "2026-03-31", self.days)["opens"], "2026-04-02")

    def test_any_other_day_has_no_card(self):
        self.assertIsNone(run("holidayText", "2026-12-24", self.days))
        self.assertIsNone(run("holidayText", "2026-12-25", []))


@unittest.skipUnless(shutil.which("node"), "needs Node")
class VetoTest(unittest.TestCase):
    def test_only_a_stocks_first_replayed_veto_of_the_day_counts(self):
        def row(day, time, symbol, side="BUY", decision="vetoed", r=1.0):
            return {"day": day, "time": time, "symbol": symbol, "side": side, "decision": decision, "result_r": r}
        rows = [row("2026-12-29", "09:40", "ABC", r=3.0), row("2026-12-28", "14:00", "ABC", r=2.0),  # newest first
                row("2026-12-28", "13:00", "ABC", "SELL"), row("2026-12-28", "12:40", "ABC", r=-1.0),
                row("2026-12-28", "12:35", "ABC", r=None), row("2026-12-28", "12:30", "XYZ", decision="taken")]
        self.assertEqual([r["result_r"] for r in run("firstVetoes", rows)], [-1.0, 1.0, 3.0])


@unittest.skipUnless(shutil.which("node"), "needs Node")
class AiCallsTest(unittest.TestCase):
    def test_each_call_lands_in_its_box(self):
        def row(symbol, decision, r, why=None, day="2026-12-29"):
            return {"day": day, "time": "10:00", "symbol": symbol, "side": "BUY", "decision": decision, "result_r": r, "skip_why": why}
        got = run("aiCalls", [
            row("A", "taken", 1.0), row("B", "taken", -0.5), row("C", "vetoed", 2.0, "chasing"), row("D", "vetoed", -1.0, "chasing"),
            row("D", "vetoed", -1.0, "chasing again"), row("E", "vetoed", 0, "flat"),   # a repeat; break-even isn't a win
            row("F", "vetoed", 3.0, "the gate allows one per sector"), row("G", "skipped", 3.0), row("H", "taken", None),
            row("I", "taken", 5.0, day="2026-12-11")], uses=["firstVetoes"])
        self.assertEqual({k: [r["symbol"] for r in got[k]] for k in ("tw", "tl", "vw", "vl")},
                         {"tw": ["A"], "tl": ["B"], "vw": ["C"], "vl": ["E", "D"]})
        self.assertEqual((got["n"], got["took"], got["tookAvg"]), (5, 2, 0.25))
        self.assertAlmostEqual(got["vetAvg"], 1 / 3)

    def test_what_luck_alone_could_make_of_the_gap(self):
        def rows(decision, results):
            return [{"day": "2026-12-29", "time": "10:00", "symbol": f"{decision}{i}", "side": "BUY", "decision": decision,
                     "result_r": r} for i, r in enumerate(results)]
        got = run("aiCalls", rows("taken", [1, -1, 1, -1]) + rows("vetoed", [2, 0, 2, 0]), uses=["firstVetoes"])
        self.assertAlmostEqual(got["luck"], 2 * (4 / 3 / 4 * 2) ** 0.5)  # each side: variance 4/3, over 4 trades
        self.assertIsNone(run("aiCalls", rows("taken", [1]) + rows("vetoed", [2, 0]), uses=["firstVetoes"])["luck"])

    def test_the_last_day_alone(self):
        def row(day, symbol, decision, r):
            return {"day": day, "time": "10:00", "symbol": symbol, "side": "BUY", "decision": decision, "result_r": r}
        rows = [row("2026-12-30", "X", "not placed", 1.0),   # no call that day: 29 Dec is the last one
                row("2026-12-29", "A", "taken", 1.0), row("2026-12-29", "B", "vetoed", -1.0), row("2026-12-28", "C", "taken", -1.0)]
        got = run("aiCalls", rows, True, uses=["firstVetoes"])
        self.assertEqual((got["day"], got["n"], got["tookAvg"]), ("2026-12-29", 2, 1.0))
        self.assertEqual(run("aiCalls", rows, uses=["firstVetoes"])["n"], 3)

    def test_no_calls_yet(self):
        self.assertEqual(run("aiCalls", [], uses=["firstVetoes"])["n"], 0)


@unittest.skipUnless(shutil.which("node"), "needs Node")
class PointerTest(unittest.TestCase):
    at = [{"name": "Real", "y": 40}, {"name": "S01", "y": 90}, {"name": "S02", "y": 120}]

    def test_the_line_nearest_the_finger(self):
        self.assertEqual(run("nearestLine", self.at, 100, None)["name"], "S01")
        self.assertEqual(run("nearestLine", self.at, 10, None)["name"], "Real")

    def test_a_highlighted_line_wins(self):
        self.assertEqual(run("nearestLine", self.at, 100, "S02")["name"], "S02")
        self.assertEqual(run("nearestLine", self.at, 100, "gone")["name"], "S01")  # highlighted line not on that day


@unittest.skipUnless(shutil.which("node"), "needs Node")
class PageErrorTest(unittest.TestCase):
    def test_a_page_that_fails_shows_its_error_instead_of_the_old_page(self):
        # 22 Dec: on the owner's phone the switcher said Long while the Swing page stayed underneath (a silent failure).
        src = open(PAGE).read()
        fn = re.search(r"function drawPage\(.*?\n}\n", src, re.S).group(0)
        stubs = "const card = (t, b) => '[' + b + ']', note = t => '(' + t + ')', esc = t => String(t).replace(/</g, '&lt;');\n"
        js = stubs + fn + "console.log(JSON.stringify([drawPage(() => 'ok'), drawPage(() => { throw new TypeError('x <is> undefined'); })]));"
        ok, bad = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(ok, "ok")
        self.assertIn("This page couldn't be drawn", bad)
        self.assertIn("TypeError: x &lt;is> undefined", bad)


@unittest.skipUnless(shutil.which("node"), "needs Node")
class CommonStartTest(unittest.TestCase):
    """Review 2 (24 Dec): every P&L total counts from one day, so shadows that started later compare fairly."""

    def test_a_gain_since_the_start_is_rebased_to_the_common_day(self):
        pts = [["2026-12-10", 10.0], ["2026-12-11", 21.0], ["2026-12-14", 32.0], ["2026-12-15", 10.0]]
        out = run("rebase", pts, "2026-12-14")
        self.assertEqual([d for d, _ in out], ["2026-12-14", "2026-12-15"])
        self.assertAlmostEqual(out[0][1], (1.32 / 1.21 - 1) * 100)
        self.assertAlmostEqual(out[1][1], (1.10 / 1.21 - 1) * 100)
        self.assertAlmostEqual(run("rebase", [["2026-12-15", 5.0]], "2026-12-14")[0][1], 5.0)  # started later: as it was

    def test_totals_count_only_days_from_the_common_day(self):
        intraday = [{"day": "2026-12-11", "variant": "E02-X1", "net_rs": -500, "trades": 3},
                    {"day": "2026-12-14", "variant": "E02-X1", "net_rs": 200, "trades": 2},
                    {"day": "2026-12-15", "variant": "E02-X1", "net_rs": 50, "trades": 1}]
        values = [{"day": "2026-12-11", "shadow": "S01", "value": 61000, "capital": 60000, "closed_trades": 1},
                  {"day": "2026-12-15", "shadow": "S01", "value": 61500, "capital": 60000, "closed_trades": 3},
                  {"day": "2026-12-16", "shadow": "L17", "value": 100400, "capital": 100000, "closed_trades": 0}]
        out = run("sinceTotals", intraday, values, "2026-12-14")
        self.assertEqual(out["E02-X1"], {"net": 250, "trades": 3})
        self.assertEqual(out["S01"], {"net": 500, "trades": 2})     # from its value on 11 Dec
        self.assertEqual(out["L17"], {"net": 400, "trades": 0})     # started after: from its capital


@unittest.skipUnless(shutil.which("node"), "needs Node")
class FoldTest(unittest.TestCase):
    """25 Dec (owner): an open "Show all" list folds back to its top 5 on any tap outside it."""

    def test_a_tap_outside_the_open_list_folds_it(self):
        self.assertEqual(run("foldOnTap", "feed", None, None), "feed")        # a tap on empty space
        self.assertEqual(run("foldOnTap", "feed", "sday", None), "feed")      # a tap in another list

    def test_a_tap_inside_it_or_on_its_own_button_keeps_it(self):
        self.assertIsNone(run("foldOnTap", "feed", "feed", None))             # e.g. opening a row in the list
        self.assertIsNone(run("foldOnTap", "feed", None, "feed"))             # its Show less button does it itself
        self.assertIsNone(run("foldOnTap", None, None, None))                 # nothing open


if __name__ == "__main__":
    unittest.main()

"""app/index.html: which shadows the real-vs-shadows chart shows, and which line the chart pointer reads (22 Dec),
run in Node. Skipped where Node isn't installed."""
import json
import os
import re
import shutil
import subprocess
import unittest

PAGE = os.path.join(os.path.dirname(__file__), "..", "app", "index.html")


def run(name, *args):
    src = open(PAGE).read()
    fn = re.search(rf"function {name}\(.*?\n}}\n", src, re.S).group(0)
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


if __name__ == "__main__":
    unittest.main()

"""shadows/rules.py: each shadow's rule in plain words, read from docs/STRATEGIES.md (app and dashboard)."""
import re
import unittest
from pathlib import Path

from shadows import daily, intraday, longterm, rules, swing

DOC = """
### 1a. Entries
| ID | Name | Long signal (shorts mirror it) | Stop |
|---|---|---|---|
| E04 | VWAP reclaim / loss | Previous close under VWAP, this close above it, volume up | Lowest low of the last 3 bars |

| ID | Exit |
|---|---|
| X1 | Stop, or target at 2R (default) |
| X4 | Stop to breakeven at +1R, target 2R |

| ID | Only trade when |
|---|---|
| O1 | India VIX's previous close is under 20. Under 15 calm |
| O4 | The 5-minute signal bar ends before 12:00 |

| ID | Name | Rule |
|---|---|---|
| S01 | Momentum | Top 7 momentum ranks |

| ID | Exit |
|---|---|
| CH | Chandelier exit: the stop trails 3 ATR under the highest high |

| ID | Benchmark | For |
|---|---|---|
| B01 | NIFTYBEES bought on day 1 and held | Swing and long-term |
"""


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.t = rules.parse(DOC)

    def test_table_rows_are_read_by_their_id(self):
        self.assertEqual(self.t["E04"], ["VWAP reclaim / loss", "Previous close under VWAP, this close above it, volume up",
                                         "Lowest low of the last 3 bars"])
        self.assertEqual(self.t["CH"], ["Chandelier exit: the stop trails 3 ATR under the highest high"])
        self.assertNotIn("ID", self.t)

    def test_the_morning_only_shadow_names_the_live_exit(self):
        _, text = rules.describe("E04-O4", self.t)
        self.assertIn("Exit: stop to breakeven at +1R, target 2R.", text)
        self.assertIn("Only trade when the 5-minute signal bar ends before 12:00.", text)

    def test_an_intraday_variant_spells_out_signal_stop_exit_and_filter(self):
        name, text = rules.describe("E04-O1", self.t)
        self.assertEqual(name, "VWAP reclaim / loss")
        self.assertEqual(text, "Previous close under VWAP, this close above it, volume up. Stop: lowest low of the last 3 bars. "
                               "Exit: stop, or target at 2R (default). Only trade when India VIX's previous close is under 20. "
                               "Under 15 calm.")

    def test_a_swing_exit_variant_adds_its_exit(self):
        self.assertEqual(rules.describe("S01-CH", self.t),
                         ("Momentum", "Top 7 momentum ranks. Exit instead: chandelier exit: the stop trails 3 ATR under the highest high."))

    def test_a_benchmark_reads_its_row_without_the_pool_suffix(self):
        self.assertEqual(rules.describe("B01-long", self.t), ("NIFTYBEES bought on day 1 and held", ""))

    def test_every_shadow_that_runs_has_a_rule_in_the_doc(self):
        out = rules.all_rules()
        names = set(intraday.VARIANTS) | set(swing.STRATEGIES) | set(longterm.STRATEGIES) | {"A01", "A02"} | \
            {"B01-swing", "B02-swing", "B01-long", "B02-long"}
        self.assertEqual(names - set(out), set())
        for name in names:
            self.assertTrue(out[name]["name"], name)
        self.assertIn("15-20 normal", out["E02-O1"]["rule"])  # the India VIX ranges
        self.assertEqual(out["E02-O1"]["family"], "intraday overlays")


class AppMatchesTheDocTest(unittest.TestCase):
    page = (Path(__file__).resolve().parent.parent / "app" / "index.html").read_text()

    def test_the_app_vix_levels_are_the_o1_ranges_in_the_doc(self):
        levels = re.search(r"const VIX_LEVELS = (\[.*?\]);\n", self.page).group(1)
        pairs = re.findall(r'\[(\d+|Infinity), "(\w+)"', levels)
        self.assertEqual(pairs, [("15", "Calm"), ("20", "Normal"), ("25", "Nervous"), ("Infinity", "Fearful")])
        self.assertIn("under 15 calm, 15-20 normal, 20-25 nervous, over 25 fearful", rules.DOC.read_text())

    def test_the_app_benchmarks_are_ledgers_that_exist(self):
        bench = re.search(r'const BENCH = \{swing: "([\w-]+)", long_term: "([\w-]+)"\}', self.page).groups()
        self.assertEqual(set(bench) - set(daily.BENCHMARKS), set())


if __name__ == "__main__":
    unittest.main()

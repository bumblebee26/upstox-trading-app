"""shadows/rules.py: each shadow's rule in plain words, read from docs/STRATEGIES.md (app and dashboard)."""
import unittest

from shadows import intraday, longterm, rules, swing

DOC = """
### 1a. Entries
| ID | Name | Long signal (shorts mirror it) | Stop |
|---|---|---|---|
| E04 | VWAP reclaim / loss | Previous close under VWAP, this close above it, volume up | Lowest low of the last 3 bars |

| ID | Exit |
|---|---|
| X1 | Stop, or target at 2R (default) |

| ID | Only trade when |
|---|---|
| O1 | India VIX's previous close is under 20. Under 15 calm |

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


if __name__ == "__main__":
    unittest.main()

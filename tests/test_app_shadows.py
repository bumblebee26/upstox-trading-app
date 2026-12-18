"""app/index.html dayNets: each shadow's net for the last day (intraday from its trades, ledgers from the value
change), run in Node. Skipped where Node isn't installed."""
import json
import os
import re
import shutil
import subprocess
import unittest

PAGE = os.path.join(os.path.dirname(__file__), "..", "app", "index.html")


def day_nets(day, intraday, values):
    src = open(PAGE).read()
    fn = re.search(r"function dayNets\(.*?\n}\n", src, re.S).group(0)
    js = f"{fn}\nconsole.log(JSON.stringify(dayNets({json.dumps(day)}, {json.dumps(intraday)}, {json.dumps(values)})));"
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(shutil.which("node"), "needs Node")
class DayNetsTest(unittest.TestCase):
    def test_intraday_day_and_ledger_change(self):
        intraday = [{"day": "2026-12-14", "variant": "E02-X4", "net_rs": 120.5},
                    {"day": "2026-12-12", "variant": "E02-X4", "net_rs": -50}]
        values = [{"day": "2026-12-12", "shadow": "S01", "value": 100500, "capital": 100000},
                  {"day": "2026-12-14", "shadow": "S01", "value": 100200, "capital": 100000},
                  {"day": "2026-12-14", "shadow": "L01", "value": 100300, "capital": 100000},
                  {"day": "2026-12-12", "shadow": "L02", "value": 99000, "capital": 100000}]
        out = day_nets("2026-12-14", intraday, values)
        self.assertEqual(out, {"E02-X4": 120.5, "S01": -300, "L01": 300})  # L01's first day: against its capital; L02 had no day



@unittest.skipUnless(shutil.which("node"), "needs Node")
class LinkifyTest(unittest.TestCase):
    def test_links_open_and_text_stays_escaped(self):
        src = open(PAGE).read()
        esc = re.search(r"const esc = .*?;\n", src).group(0)
        fn = re.search(r"const linkify = .*?\);  //[^\n]*\n", src, re.S).group(0)
        js = esc + fn + 'console.log(linkify("🟢 BUY <ABC>\\nUpstox ↗ https://upstox.com/stocks/abc/INE1?a=1&b=2"));'  # isolation-ok: Upstox's site
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout.strip()
        self.assertIn("&lt;ABC&gt;", out)
        self.assertIn('<a href="https://upstox.com/stocks/abc/INE1?a=1&amp;b=2" target="_blank" rel="noopener">Upstox ↗</a>', out)  # isolation-ok


if __name__ == "__main__":
    unittest.main()

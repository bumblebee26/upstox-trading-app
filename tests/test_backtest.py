"""backtest/run.py: every intraday shadow rule on the minute history (train 2022-24, check 2025-26)."""
import tempfile
import unittest

from backtest import backfill as bf
from backtest import run as bt
from core import costs, storage
from shadows import sim

from tests.test_shadow_sim import charges, flat_after, m


class BookTest(unittest.TestCase):
    def test_booking_simulated_signals_gives_the_shadows_own_day(self):  # the split must change nothing
        candles = [m("09:15", 100, 100.5, 99.8, 100.2)] + flat_after("09:16", 100.2)
        sigs = [sim.Signal(symbol=f"S{i}", key=f"K{i}", side="BUY", signal_time=f"2026-12-14T{10 + i // 6}:{(i % 6) * 10:02d}",
                           stop=99.0) for i in range(12)]
        by_key = {f"K{i}": candles for i in range(12)}
        cands = sim.simulate_all(sigs, by_key, "X1", {})
        self.assertEqual(sim.book(cands, charges), sim.run_day(sigs, by_key, "X1", charges, five_vwap={}))


class ChargesTest(unittest.TestCase):
    def test_upstox_intraday_charges_match_upstoxs_own_replies(self):
        # Upstox's charges service on 2 Dec 2026 (RELIANCE at ₹1,000, product I): brokerage ₹20 or 0.06%.
        for qty, side, upstox_total in ((2, "BUY", 1.55), (2, "SELL", 1.99), (50, "BUY", 26.98),
                                        (50, "SELL", 37.98), (200, "BUY", 37.08), (200, "SELL", 81.08)):
            self.assertAlmostEqual(costs.intraday_estimate(qty, side, 1000.0), upstox_total, delta=0.02)


class StatsTest(unittest.TestCase):
    def test_the_numbers_for_one_rule(self):
        days = {"2022-01-03": {"n": 2, "wins": 1, "net": 300.0, "r": [1.5, -0.75]},
                "2022-01-04": {"n": 1, "wins": 0, "net": -400.0, "r": [-1.0]},
                "2022-01-05": {"n": 1, "wins": 1, "net": 250.0, "r": [1.25]}}
        s = bt.stats(days)
        self.assertEqual((s["trades"], s["win_pct"], s["avg_r"]), (4, 50.0, 0.25))
        self.assertEqual(s["net_rs"], 150.0)
        self.assertEqual(s["worst_drawdown_rs"], -400.0)  # 300 -> -100 -> 150
        self.assertEqual(s["profit_factor"], round((1.5 + 1.25) / (0.75 + 1.0), 2))

    def test_gated_and_stressed_views(self):
        # council review (2 Dec): judge each rule only on trades the real cost gate would take, and again with
        # charges 1.5 times higher
        days = {"2025-01-02": {"n": 2, "wins": 1, "net": 200.0, "r": [1.0, -0.5], "g": [True, False],
                               "nets": [400.0, -200.0], "ch": [40.0, 60.0], "cr": [0.1, 0.15]}}
        g = bt.view(days, gated=True)["2025-01-02"]
        self.assertEqual((g["n"], g["wins"], g["net"], g["r"]), (1, 1, 400.0, [1.0]))
        x = bt.view(days, gated=True, cost_x=1.5)["2025-01-02"]
        self.assertEqual((x["net"], x["r"]), (380.0, [0.95]))  # half the ₹40 charges (0.1R) more
        old = {"2022-01-03": {"n": 1, "wins": 0, "net": -400.0, "r": [-1.0]}}  # results saved before 2 Dec
        self.assertEqual(bt.view(old, gated=True), old)

    def test_holds_up_only_with_an_edge_in_both_periods_and_enough_trades(self):
        good = {"trades": 40, "avg_r": 0.2, "profit_factor": 1.3}
        self.assertTrue(bt.holds(good, good))
        self.assertFalse(bt.holds(good, dict(good, avg_r=-0.1)))
        self.assertFalse(bt.holds(good, dict(good, trades=12)))

    def test_periods(self):
        self.assertEqual((bt.period("2024-12-31"), bt.period("2025-01-01")), ("train", "check"))


class YearTest(unittest.TestCase):
    def setUp(self):
        self.store = storage.Local(tempfile.mkdtemp())
        daily = [{"ts": f"2021-{mo:02d}-{d:02d}T00:00:00+05:30", "open": 100, "high": 101, "low": 99, "close": 100,
                  "volume": 10_000_000} for mo in (11, 12) for d in range(1, 29)]
        day = "2022-01-03"
        one = [m("09:15", 100, 100.2, 99.9, 100.1, 50_000)] + flat_after("09:16", 100.1, until="09:29")
        one += [m(f"09:{30 + i:02d}", 100.5 + i * 0.1, 100.7 + i * 0.1, 100.4 + i * 0.1, 100.6 + i * 0.1, 90_000)
                for i in range(20)]  # a strong move up after the first 15 minutes
        one += flat_after("09:50", 102.5)
        one = [dict(c, ts=day + c["ts"][10:]) for c in one]
        for sym in ("ABC", "XYZ"):
            self.store.put(f"history/daily/{sym}.json.gz", bf.pack(daily, "2026-11"))
            self.store.put(f"history/minutes/2022/{sym}.json.gz", bf.pack(one, "2022-12"))
        self.store.put("history/minutes/2022/_Nifty 50.json.gz", bf.pack(one, "2022-12"))
        self.store.put("history/daily/_Nifty 50.json.gz", bf.pack(daily, "2026-11"))
        self.store.put("history/daily/_India VIX.json.gz", bf.pack(daily, "2026-11"))

    def test_a_year_runs_every_rule_and_saves_its_days(self):
        out = bt.run_year(2022, self.store, members={"ABC": {"industry": "Other"}, "XYZ": {"industry": "Other"}})
        self.assertEqual(out["stock_days"], 2)
        saved = bt.load_results(self.store, 2022)
        self.assertEqual(set(saved), set(bt.VARIANTS))
        traded = {v: d for v, d in saved.items() if d}
        self.assertTrue(traded, "the move up should give at least one rule a trade")
        for days in traded.values():
            for d in days.values():
                self.assertEqual(len(d["g"]), d["n"])  # each trade: would the real gate take it, its charges
            self.assertEqual(set(days), {"2022-01-03"})
            self.assertLessEqual(days["2022-01-03"]["n"], 2)  # one entry per stock
        # review 2: each day labelled with its type from facts known at 09:15 (flat Nifty, flat VIX: Flat, calm)
        self.assertEqual(bt.load_daytypes(self.store, 2022), {"2022-01-03": {"type": "Flat, calm", "expiry": False}})


class DayTypeReportTest(unittest.TestCase):
    """Review 2 (24 Dec): which rule did best on each type of day, against the bar the AI must meet before it may pick
    a rule by day type: 200 trades and 40 days of the type in both periods, +0.2R after costs in the check period,
    and a positive net over the type's latest 20 days."""

    def days(self, start_year, n, r):
        out = {}
        for i in range(n):
            out[f"{start_year}-{1 + i // 28:02d}-{1 + i % 28:02d}"] = {"n": 5, "wins": 3 if r > 0 else 1, "net": r * 400 * 5,
                                                                    "r": [r] * 5, "g": [True] * 5, "nets": [r * 400] * 5,
                                                                    "ch": [10.0] * 5, "cr": [0.02] * 5}
        return out

    def test_a_rule_with_an_edge_on_enough_days_of_its_type_passes(self):
        good = self.days(2023, 45, 0.3) | self.days(2025, 45, 0.3)
        thin = self.days(2023, 10, 0.5) | self.days(2025, 10, 0.5)
        types = {d: {"type": "Trend up, calm", "expiry": False} for d in good}
        out = bt.by_day_type({"E09-X4": good, "E02-X4": thin}, types)
        up = out["Trend up, calm"]
        self.assertEqual(up["days"], {"train": 45, "check": 45})
        self.assertEqual(up["passing"], ["E09-X4"])  # E02-X4 has the better R but too few trades
        self.assertEqual(out["Gap up"]["days"], {"train": 0, "check": 0})

    def test_a_weak_check_period_or_a_bad_recent_run_fails(self):
        weak = self.days(2023, 45, 0.3) | self.days(2025, 45, 0.1)
        late = self.days(2023, 45, 0.3) | self.days(2025, 40, 0.9) | self.days(2026, 20, -0.5)  # check avg +0.43R
        types = {d: {"type": "Flat, calm", "expiry": False} for d in set(weak) | set(late)}
        self.assertEqual(bt.by_day_type({"A": weak, "B": late}, types)["Flat, calm"]["passing"], [])


class PaperCheckTest(unittest.TestCase):
    """Did the paper shadows trade what the backtest says they would have, on the days both cover? (LinkedIn
    review: a backtest only counts if it reproduces the paper results.)"""
    def test_days_both_cover_are_compared_trade_count_and_net(self):
        import gzip
        import json
        store = storage.Local(tempfile.mkdtemp())
        store.put("backtest/results/2026.json.gz", gzip.compress(json.dumps({
            "E01-X1": {"2026-11-27": {"n": 2, "wins": 1, "net": 120.0, "r": [1, -1]}},
            "E02-X1": {"2026-11-27": {"n": 1, "wins": 0, "net": -50.0, "r": [-1]}},
            "E03-X1": {"2026-11-20": {"n": 1, "wins": 1, "net": 80.0, "r": [1]}}}).encode()))  # no paper that day
        storage.put_json("shadows/intraday/2026-11-27.json", {"day": "2026-11-27", "variants": {
            "E01-X1": {"trades": [{}, {}], "net_rs": 118.5},           # same trades, ₹1.50 apart (charges)
            "E02-X1": {"trades": [], "net_rs": 0.0},                   # the backtest traded, the paper didn't
            "E04-X1": {"trades": [{}], "net_rs": 30.0},                # the paper traded, the backtest didn't
            "A01": {"trades": [{}], "net_rs": 10.0}}}, store=store)    # AI splits aren't backtested
        out = bt.paper_check(store, [2026])
        self.assertEqual(out["days"], ["2026-11-27"])
        rows = {r["variant"]: r for r in out["rows"]}
        self.assertEqual(set(rows), {"E01-X1", "E02-X1", "E04-X1"})
        self.assertEqual((rows["E01-X1"]["same"], rows["E01-X1"]["net_gap"]), (True, 1.5))
        self.assertEqual((rows["E02-X1"]["same"], rows["E02-X1"]["test_n"], rows["E02-X1"]["paper_n"]), (False, 1, 0))
        self.assertEqual((rows["E04-X1"]["same"], rows["E04-X1"]["test_n"]), (False, 0))
        self.assertEqual(out["summary"], {"variant_days": 3, "same": 1, "same_pct": 33.3})

    def test_no_overlap_says_when_the_first_comparison_comes(self):
        # 3 Dec 2026: the minute history runs to the last full month (30 Nov), the paper shadows start on 1 Dec
        import gzip
        import json
        store = storage.Local(tempfile.mkdtemp())
        store.put("backtest/results/2026.json.gz", gzip.compress(json.dumps({
            "E01-X1": {"2026-11-30": {"n": 1, "wins": 1, "net": 80.0, "r": [1]}}}).encode()))
        storage.put_json("shadows/intraday/2026-12-01.json", {"variants": {}}, store=store)
        out = bt.paper_check(store, [2026])
        self.assertEqual((out["days"], out["history_to"], out["paper_from"]), ([], "2026-11-30", "2026-12-01"))
        self.assertIn("history ends 30 Nov and the paper shadows start 1 Dec", bt.paper_note(out))
        self.assertIn("after the backfill adds December", bt.paper_note(out))


if __name__ == "__main__":
    unittest.main()

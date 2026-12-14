"""trader/exits.py: the live pool's exit rules match the shadows' (same candles, same exit), and the weekly choice."""
import unittest

from shadows import sim
from trader import exits
from tests.test_shadow_sim import flat_after, m


def live(candles, rule, five_vwap=None):
    """Walk a position the way the engine does: fill at the 10:00 open, then one step per finished minute."""
    entry = sim._slip(candles[0]["open"], "BUY")
    p = exits.new_position_fields("BUY", entry, 99.0, rule)
    p["opened_at"] = candles[0]["ts"][:16]
    for c in candles:
        if c["ts"][11:16] >= sim.SQUARE_OFF:
            return "square_off", c["ts"][11:16]
        if p.get("exit_next"):
            return p["exit_next"], c["ts"][11:16]
        out = exits.step(p, c, (five_vwap or {}).get(exits.bar_end(c)))
        if out:
            return out[1], c["ts"][11:16]
    return "close", candles[-1]["ts"][11:16]


class ParityTest(unittest.TestCase):
    CASES = {
        "target": [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 103),
        "stop": [m("10:00", 100, 100, 100, 100), m("10:01", 99.5, 99.6, 98.5, 98.7)] + flat_after("10:02", 98.7),
        "trail": [m(f"10:{i:02d}", 100 + i * 0.5, 100 + i * 0.5 + 0.2, 100 + i * 0.5 - 0.1, 100 + i * 0.5 + 0.1)
                  for i in range(11)] + [m("10:11", 104.8, 104.9, 102.0, 102.2)] + flat_after("10:12", 102.2),
        "breakeven": [m("10:00", 100, 100, 100, 100), m("10:01", 100.5, 101.2, 100.5, 101.1)] +
                     [m("10:02", 101, 101, 99.9, 100)] + flat_after("10:03", 100),
        "flat": [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 100.3),
        "below_vwap": [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 99.7),
        "target_3r": [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 103.5),
    }

    def test_each_live_exit_matches_the_shadow_simulator(self):
        vwap = {f"{h:02d}:{mm:02d}": 99.9 for h in range(9, 16) for mm in range(0, 60, 5)}
        sig = sim.Signal(symbol="A", key="K", side="BUY", signal_time="2026-12-14T10:00", stop=99.0)
        for rule in exits.LIVE:
            for name, candles in self.CASES.items():
                with self.subTest(rule=rule, case=name):
                    t = sim.simulate_trade(sig, candles, rule, {"K": vwap}["K"])
                    self.assertEqual(live(candles, rule, vwap), (t["exit_reason"], t["exit_time"][11:16]))


def day(variants):
    return {"variants": {n: {"trades": [{"r": r} for r in rs]} for n, rs in variants.items()}}


class ChooseTest(unittest.TestCase):
    def test_the_best_average_with_30_trades_wins(self):
        days = [day({"E02-X3": [0.5] * 15, "E02-X4": [0.1] * 15, "E02-X7": [2.0] * 5})] * 2
        self.assertEqual(exits.choose(days)["E02"], "X3")  # X7 is better but has only 10 trades

    def test_x4_when_no_exit_has_enough_trades(self):
        self.assertEqual(exits.choose([day({"E04-X3": [1.0] * 29})])["E04"], "X4")
        self.assertEqual(exits.choose([])["E09"], "X4")

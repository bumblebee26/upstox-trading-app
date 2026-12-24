"""shadows.sim: one strategy's paper day on 1-minute candles (fills, exits, sizing, costs, caps)."""
import unittest

from shadows import sim


def m(hhmm, o, h, l, c, v=1000):
    return {"ts": f"2026-12-14T{hhmm}:00+05:30", "open": o, "high": h, "low": l, "close": c, "volume": v}


def flat_after(start_hhmm, price, until="15:29"):
    h, mm = map(int, start_hhmm.split(":"))
    out = []
    while f"{h:02d}:{mm:02d}" <= until:
        out.append(m(f"{h:02d}:{mm:02d}", price, price + 0.1, price - 0.1, price))
        mm += 1
        if mm == 60:
            h, mm = h + 1, 0
    return out


def charges(key, qty, side, price):
    return 10.0


class ExitTest(unittest.TestCase):
    def trade(self, candles, exit_rule="X1", side="BUY", stop=99.0, target=None):
        sig = sim.Signal(symbol="ABC", key="K", side=side, signal_time="2026-12-14T10:00", stop=stop, target=target)
        return sim.simulate_trade(sig, candles, exit_rule, five_vwap=None)

    def test_fill_at_next_minute_open_with_slippage_then_target(self):
        candles = [m("10:00", 100, 100.2, 99.8, 100), m("10:01", 100.5, 103, 100.4, 102.9)] + flat_after("10:02", 103)
        t = self.trade(candles)
        self.assertEqual(t["entry_time"][11:16], "10:00")
        self.assertEqual(t["entry"], round(100 * 1.0005, 2))
        self.assertEqual(t["exit_reason"], "target")
        self.assertAlmostEqual(t["exit"], t["entry"] + 2 * (t["entry"] - 99.0), places=2)

    def test_stop_counts_first_when_a_candle_touches_both(self):
        candles = [m("10:00", 100, 100, 100, 100), m("10:01", 100, 104, 98, 101)] + flat_after("10:02", 101)
        self.assertEqual(self.trade(candles)["exit_reason"], "stop")

    def test_stop_gap_through_fills_at_the_open(self):
        candles = [m("10:00", 100, 100, 100, 100), m("10:01", 97, 97.5, 96, 97)] + flat_after("10:02", 97)
        t = self.trade(candles)
        self.assertEqual(t["exit"], round(97 * 0.9995, 2))

    def test_a_stock_whose_trading_stopped_early_closes_at_its_last_candle(self):
        # Aug-Dec 2026: continuous trading in F&O stocks stopped at 15:15, so their minute history ends at 15:14.
        candles = [m("10:00", 100, 100, 100, 100)] + [c for c in flat_after("10:01", 100.5) if c["ts"][11:16] < "15:15"]
        t = self.trade(candles, exit_rule="X6")
        self.assertEqual((t["exit_reason"], t["exit_time"][11:16]), ("close", "15:14"))

    def test_square_off_at_1515(self):
        candles = [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 100.5)
        t = self.trade(candles, exit_rule="X6")
        self.assertEqual((t["exit_reason"], t["exit_time"][11:16]), ("square_off", "15:15"))

    def test_trailing_stop_locks_gains(self):
        up = [m(f"10:{i:02d}", 100 + i * 0.5, 100 + i * 0.5 + 0.2, 100 + i * 0.5 - 0.1, 100 + i * 0.5 + 0.1)
              for i in range(0, 11)]  # climbs to ~105
        down = [m("10:11", 104.8, 104.9, 102.0, 102.2)] + flat_after("10:12", 102.2)
        t = self.trade(up + down, exit_rule="X3")
        self.assertEqual(t["exit_reason"], "trail")
        self.assertGreater(t["exit"], t["entry"])

    def test_time_stop_after_60_minutes(self):
        candles = [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 100.3)
        t = self.trade(candles, exit_rule="X5")
        self.assertEqual((t["exit_reason"], t["exit_time"][11:16]), ("time", "11:00"))

    def test_short_side(self):
        candles = [m("10:00", 100, 100, 100, 100), m("10:01", 99.5, 99.6, 97, 97.1)] + flat_after("10:02", 97)
        t = self.trade(candles, side="SELL", stop=101.0)
        self.assertEqual(t["exit_reason"], "target")
        self.assertLess(t["exit"], t["entry"])

    def test_explicit_target_used(self):
        candles = [m("10:00", 100, 100, 100, 100), m("10:01", 100, 100.8, 99.9, 100.7)] + flat_after("10:02", 100.7)
        self.assertEqual(self.trade(candles, target=100.6)["exit_reason"], "target")


class DayTest(unittest.TestCase):
    def test_sizing_costs_and_caps(self):
        candles = [m("10:00", 100, 100, 100, 100), m("10:01", 100, 103, 100, 103)] + flat_after("10:02", 103)
        sigs = [sim.Signal(symbol=f"S{i}", key=f"K{i}", side="BUY", signal_time="2026-12-14T10:00", stop=99.0)
                for i in range(7)]
        trades = sim.run_day(sigs, {f"K{i}": candles for i in range(7)}, "X1", charges, five_vwap={})
        self.assertEqual(len(trades), 5)  # at most 5 open at once
        t = trades[0]
        self.assertEqual(t["qty"], 380)  # ₹400 risk / ₹1.05 a share, under the 30% margin cap of 599 shares
        self.assertAlmostEqual(t["net_rs"], round((t["exit"] - t["entry"]) * t["qty"] - 20.0, 2))

    def test_each_trade_says_whether_the_real_cost_gate_would_take_it(self):
        # council review (2 Dec): shadows still trade, but each trade records its costs (charges + 2 x slippage) as
        # a share of its risk, and whether that is within the real pool's 30% limit
        candles = [m("10:00", 100, 100, 100, 100), m("10:01", 100, 103, 100, 103)] + flat_after("10:02", 103)
        wide = sim.run_day([sim.Signal(symbol="A", key="K", side="BUY", signal_time="2026-12-14T10:00", stop=99.0)],
                           {"K": candles}, "X1", charges, five_vwap={})[0]
        self.assertEqual((wide["cost_share_pct"], wide["gate_ok"]), (14.5, True))  # (₹20 + ₹38) / ₹399
        tight = sim.run_day([sim.Signal(symbol="A", key="K", side="BUY", signal_time="2026-12-14T10:00", stop=99.95)],
                            {"K": candles}, "X1", charges, five_vwap={})[0]
        self.assertEqual((tight["cost_share_pct"], tight["gate_ok"]), (133.4, False))  # a 0.1% stop

    def test_open_positions_never_use_more_margin_than_the_pool(self):
        candles = [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 100.2)
        sigs = [sim.Signal(symbol=f"S{i}", key="K", side="BUY", signal_time="2026-12-14T10:00", stop=99.95)
                for i in range(5)]  # tiny stops: each wants the 30% cap (₹12,000 margin)
        trades = sim.run_day(sigs, {"K": candles}, "X6", charges, five_vwap={})
        margin = sum(t["qty"] * t["entry"] / sim.LEVERAGE for t in trades)
        self.assertLessEqual(margin, sim.CAPITAL)

    def test_one_entry_per_stock_and_ten_a_day(self):
        candles = [m("10:00", 100, 100, 100, 100), m("10:01", 100, 100, 98, 98)] + flat_after("10:02", 98)
        sigs = [sim.Signal(symbol=f"S{i % 12}", key="K", side="BUY", signal_time=f"2026-12-14T1{i // 12}:{i % 12:02d}",
                           stop=99.0) for i in range(24)]
        trades = sim.run_day(sigs, {"K": candles + []}, "X1", charges, five_vwap={})
        self.assertLessEqual(len(trades), 10)
        self.assertEqual(len({t["symbol"] for t in trades}), len(trades))

    def test_charges_unavailable_skips_the_trade(self):
        candles = [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 100)
        sig = sim.Signal(symbol="A", key="K", side="BUY", signal_time="2026-12-14T10:00", stop=99.0)
        self.assertEqual(sim.run_day([sig], {"K": candles}, "X1", lambda *a: None, five_vwap={}), [])


if __name__ == "__main__":
    unittest.main()


class SoftExitTest(unittest.TestCase):
    """X8: a 5-minute close past the stop exits, a hard stop at 1.5x guards inside the bar, and the size comes
    from the hard stop. X9: two falling 5-minute closes past the entry exit early."""

    def trade(self, candles, exit_rule):
        sig = sim.Signal(symbol="ABC", key="K", side="BUY", signal_time="2026-12-14T10:00", stop=99.0)
        return sim.simulate_trade(sig, candles, exit_rule, five_vwap=None)

    def test_x8_a_wick_through_the_stop_does_not_exit(self):
        candles = [m("10:00", 100, 100, 100, 100), m("10:01", 100, 100, 98.8, 99.5)] + \
            [m(f"10:{i:02d}", 100, 100.1, 99.9, 100) for i in range(2, 30)] + flat_after("10:30", 102.5)
        t = self.trade(candles, "X8")
        self.assertEqual(t["exit_reason"], "target")
        self.assertAlmostEqual(t["risk_per_share"], 1.5 * (t["entry"] - 99.0), places=3)

    def test_x8_a_close_below_the_stop_exits_at_the_next_open(self):
        candles = [m("10:00", 100, 100, 100, 100)] + [m(f"10:0{i}", 99.5, 99.5, 98.9, 98.9) for i in range(1, 5)] + \
            flat_after("10:05", 98.9)
        t = self.trade(candles, "X8")
        self.assertEqual((t["exit_reason"], t["exit_time"][11:16]), ("candle_stop", "10:05"))

    def test_x8_the_hard_stop_still_fires_inside_the_bar(self):
        candles = [m("10:00", 100, 100, 100, 100), m("10:01", 99, 99, 98.0, 98.2)] + flat_after("10:02", 98.2)
        t = self.trade(candles, "X8")
        self.assertEqual(t["exit_reason"], "stop")
        self.assertLess(t["exit"], 98.6)

    def test_x9_two_falling_closes_below_the_entry_exit_early(self):
        candles = [m("10:00", 100, 100, 100, 100)] + [m(f"10:0{i}", 99.8, 99.9, 99.7, 99.8) for i in range(1, 5)] + \
            [m(f"10:0{i}", 99.5, 99.6, 99.4, 99.5) for i in range(5, 10)] + flat_after("10:10", 99.5)
        t = self.trade(candles, "X9")
        self.assertEqual((t["exit_reason"], t["exit_time"][11:16]), ("weak", "10:10"))

    def test_x9_holds_while_closes_stay_above_the_entry(self):
        candles = [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 100.3)
        self.assertEqual(self.trade(candles, "X9")["exit_reason"], "square_off")


class ThreeRTargetTest(unittest.TestCase):
    """X10: target 3R. A move to 2R (where X4's target sits) does not exit; a move to 3R does."""

    def trade(self, candles):
        sig = sim.Signal(symbol="ABC", key="K", side="BUY", signal_time="2026-12-14T10:00", stop=99.0)
        return sim.simulate_trade(sig, candles, "X10", five_vwap=None)

    def test_x10_holds_past_2r(self):
        candles = [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 102.5)
        self.assertEqual(self.trade(candles)["exit_reason"], "square_off")

    def test_x10_exits_at_3r(self):
        candles = [m("10:00", 100, 100, 100, 100)] + flat_after("10:01", 103.5)
        t = self.trade(candles)
        self.assertEqual(t["exit_reason"], "target")
        self.assertGreaterEqual(t["exit"], round(t["entry"] + 3 * t["risk_per_share"], 2))  # the open was past it


class StopFloorTest(unittest.TestCase):
    """24 Dec review: the live pool moves a setup's stop out to the cost floor (trader/risk.floor_stop), so the
    shadows that choose its exits must test that stop, not the setup's narrow one."""

    def test_a_narrow_stop_moves_out_to_the_live_floor(self):
        pct = sim.floor_pct(500.0)
        self.assertGreaterEqual(pct, 1.0)   # ₹200 risk: at 0.2% the charges would be far over 20% of the risk
        self.assertLessEqual(pct, 2.5)
        self.assertEqual(sim.floor_stop(500.0, 499.0, "BUY"), round(500 - 500 * pct / 100, 2))
        self.assertEqual(sim.floor_stop(500.0, 501.0, "SELL"), round(500 + 500 * pct / 100, 2))

    def test_a_wide_stop_stays(self):
        self.assertEqual(sim.floor_stop(500.0, 480.0, "BUY"), 480.0)

    def test_the_cost_share_matches_the_live_engine(self):
        from trader import engine
        self.assertEqual(sim.COST_SHARE_PCT, engine.LOW_COST_SHARE_PCT)

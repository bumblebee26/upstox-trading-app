"""trader/messages.py: the trade message for a signal."""
import unittest

from trader import messages


class SignalTradeTest(unittest.TestCase):
    def test_a_trailing_exit_shows_no_target_and_names_its_rule(self):
        text = messages.proposal(side="SELL", symbol="SPORTKING", setup="VWAP loss", qty=39, entry=262.67, target=None,
                                 stop=268.35, risk_rs=221.52, rr=None, pros="E04 signal", cons="", council=None,
                                 decision="placed by the AI", exit_note="trailing stop 1R behind the best price from +1R")
        self.assertIn("39 @ ₹262.67 · 🎯 none · 🛑 ₹268.35 · risk ₹221.52\n", text)
        self.assertIn("Exit: trailing stop 1R behind the best price from +1R", text)

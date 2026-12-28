"""shadows.replay_old (one-off, 28 Dec): the vetoes of 14-24 Dec, judged again like today's."""
import json
import tempfile
import unittest
from datetime import date
from unittest import mock

from core import journal, storage
from shadows import replay_old

DAY = "2026-12-22"


def candles():  # falls from 100 to 97 in half an hour, then flat to the close
    out = []
    for i in range(375):
        price = max(97.0, 100 - i * 0.1)
        out.append({"ts": f"{DAY}T{9 + (15 + i) // 60:02}:{(15 + i) % 60:02}:00+05:30", "open": price, "high": price,
                    "low": price, "close": price, "volume": 1000})
    return out


class ReplayOldTest(unittest.TestCase):
    def setUp(self):
        self.store, self.base = storage.Local(tempfile.mkdtemp()), tempfile.mkdtemp()
        common = dict(base_dir=self.base, mirror=self.store)
        for rid in ("V", "T"):
            journal.append(DAY, "review", review_id=rid, symbol=rid, key=f"NSE_EQ|{rid}", side="BUY", setup="First pullback",
                           entry=100.0, stop=99.9, at=f"{DAY}T09:15:10", exit_rule="X5", **common)
        journal.append(DAY, "skipped", review_id="V", symbol="V", why="chasing", veto=True, **common)
        journal.append(DAY, "skip_outcome", event_id="V-outcome", review_id="V", r=-22.0, **common)  # the old way
        journal.append(DAY, "fill", review_id="T", symbol="T", qty=5, price=100.0, **common)
        journal.append(DAY, "exit", review_id="T", symbol="T", net_rs=-50.0, reason="stop", **common)
        self.ux = mock.Mock()
        self.ux.historical_candles.return_value = candles()
        self.sent = {}

    def replay(self):
        return replay_old.run([date.fromisoformat(DAY)], self.store, self.ux, lambda path, body: self.sent.update({path: body}))

    def events(self):
        base = tempfile.mkdtemp()
        journal.restore(DAY, base_dir=base, mirror=self.store)
        return journal.read(DAY, base_dir=base)

    def test_the_old_result_is_replaced_and_nothing_else_changes(self):
        before = [e for e in self.events() if e["event"] != "skip_outcome"]
        self.replay()
        after = self.events()
        self.assertEqual([e for e in after if e["event"] != "skip_outcome"], before)
        got, = [e for e in after if e["event"] == "skip_outcome"]  # only the veto, once
        self.assertEqual(got["review_id"], "V")
        self.assertIn("r_before_costs", got)
        self.assertTrue(-1.6 < got["r"] < -0.9, got["r"])  # a normal loss on the real stop, not -22R
        self.ux.historical_candles.assert_called_once_with("NSE_EQ|V", "minutes", 1, date(2026, 12, 22), date(2026, 12, 22))

    def test_the_lakehouse_gets_the_whole_day(self):
        self.replay()
        body, = self.sent.values()
        self.assertEqual(list(self.sent), [f"/Volumes/upx/bronze/landing/journal/{DAY}.jsonl"])
        self.assertEqual(body, self.store.get(f"journal/{DAY}.jsonl"))
        self.assertEqual(json.loads(body.splitlines()[0])["event"], "review")

    def test_a_day_without_every_price_is_left_as_it_was(self):
        before = self.store.get(f"journal/{DAY}.jsonl")
        self.ux.historical_candles.return_value = []
        with self.assertRaises(SystemExit):
            self.replay()
        self.assertEqual((self.store.get(f"journal/{DAY}.jsonl"), self.sent), (before, {}))


if __name__ == "__main__":
    unittest.main()

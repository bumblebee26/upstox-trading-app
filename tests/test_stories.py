import json
import tempfile
import unittest
from datetime import date, datetime

from core import storage
from appdata import stories

IST_NOW = datetime(2026, 12, 7, 8, 44, tzinfo=stories.IST)
DESK = {
    "markets": [{"item": "nifty50", "label": "Nifty 50", "unit": "points", "value": 25607.2, "change_pct": -1.07,
                 "as_of": "2026-12-04"},
                {"item": "gold", "label": "Gold 999", "unit": "₹ per 10 g", "value": 128450.0, "change_pct": 2.31,
                 "as_of": "2026-12-04"}],
    "home": {"days": ["2026-11-04", "2026-12-03", "2026-12-04"],
             "series": {"Gold 999": [120000.0, 125550.0, 128450.0], "USD/INR": [88.1, 88.6, 88.7]}},
    "world": {"days": ["2026-11-04", "2026-12-03", "2026-12-04"],
              "series": {"S&P 500": [0.0, 1.5, 1.95], "Nifty 50": [0.0, -0.4, -1.56]}},
    "pools": {"swing": {"positions": [{"symbol": "PNB", "qty": 99, "avg": 150.2, "now": 152.0, "stop": 141.5}]}},
    "datasets": {
        "trading_daily": {"rows": [{"day": "2026-12-04", "pool": "intraday", "trades": 2, "wins": 1, "net_rs": -197.75,
                                    "charges_rs": 86.0, "balance": 39802.25},
                                   {"day": "2026-11-27", "pool": "intraday", "trades": 3, "wins": 2, "net_rs": 640.0,
                                    "charges_rs": 90.0, "balance": 40640.0}]},
        "trades": {"rows": [{"trade_date": "2026-12-04", "pool": "intraday", "symbol": "COHANCE", "net_rs": -197.75,
                             "exit_reason": "stop", "setup": "ORB long"}]},
        "watchlist": {"rows": [{"day": "2026-12-04", "symbol": "TRENT", "move_pct": 3.4, "reason": "volume 2.1x"}]},
    },
}
BRIEF = {"day": "2026-12-07", "vix": 16.1, "vix_level": "normal", "nifty": {"close": 25607.2, "pct": -1.07}}
GOOD = {"stories": [{"id": "overnight", "title": "Gold's big week", "emoji": "🪙", "slides": [
    {"headline": "Gold at a new high", "text": "Gold 999 rose 2.31% to ₹1,28,450 on 4 Dec, its best day in a month.",
     "mood": "up", "visual": {"type": "big", "label": "Gold 999", "value": 128450.0, "unit": "₹", "delta_pct": 2.31}},
    {"headline": "Rupee steady", "text": "USD/INR sat near 88.7.", "visual": {"type": "none"}}]}]}


def stores():
    return storage.Local(tempfile.mkdtemp()), storage.Local(tempfile.mkdtemp())


class CheckTest(unittest.TestCase):
    def allowed(self):
        return stories.numbers({"desk": DESK, "brief": BRIEF})

    def test_a_good_story_passes(self):
        kept, notes = stories.check(GOOD["stories"], self.allowed())
        self.assertEqual(len(kept[0]["slides"]), 2)
        self.assertEqual(notes, [])

    def test_a_made_up_number_drops_the_slide(self):
        bad = json.loads(json.dumps(GOOD["stories"]))
        bad[0]["slides"][0]["text"] = "Gold rose 7.4% to ₹1,40,000."
        kept, notes = stories.check(bad, self.allowed())
        self.assertEqual(len(kept[0]["slides"]), 1)
        self.assertIn("7.4", notes[0])

    def test_a_made_up_number_in_a_picture_drops_the_slide(self):
        bad = json.loads(json.dumps(GOOD["stories"]))
        bad[0]["slides"][0]["visual"]["value"] = 999999
        kept, _ = stories.check(bad, self.allowed())
        self.assertEqual(len(kept[0]["slides"]), 1)

    def test_advice_drops_the_slide(self):
        bad = json.loads(json.dumps(GOOD["stories"]))
        bad[0]["slides"][1]["text"] = "Good time to buy gold now."
        kept, notes = stories.check(bad, self.allowed())
        self.assertEqual(len(kept[0]["slides"]), 1)
        self.assertIn("advice", notes[0])

    def test_a_wrong_shape_is_dropped(self):
        kept, notes = stories.check([{"title": "x", "slides": [{"headline": 5}]}, "nonsense"], self.allowed())
        self.assertEqual(kept, [])
        self.assertTrue(notes)

    def test_dates_times_and_names_numbers_are_fine(self):
        s = [{"id": "a", "title": "Nifty 50 on 4 Dec", "slides": [
            {"headline": "Nifty 50 at 09:15", "text": "The Nifty 50 closed 1.07% lower on 4 Dec 2026.", "visual": {"type": "none"}}]}]
        kept, notes = stories.check(s, self.allowed())
        self.assertEqual((len(kept), notes), (1, []))


class RunTest(unittest.TestCase):
    def setUp(self):
        self.app, self.state = stores()
        storage.put_json(stories.DESK, DESK, store=self.app)
        storage.put_json("brief/2026-12-07.json", BRIEF, store=self.state)
        self.prompts = []

    def ask(self, answer):
        def run(prompt, timeout, model):
            self.prompts.append((prompt, model))
            if isinstance(answer, Exception):
                raise answer
            return "Here you go:\n" + json.dumps(answer)
        return run

    def test_morning_stories_are_saved_for_today(self):
        out = stories.run("morning", IST_NOW, self.app, self.state, ask=self.ask(GOOD))
        saved = storage.get_json(stories.STORIES, store=self.app)
        self.assertEqual(saved["daily"]["day"], "2026-12-07")
        self.assertEqual(saved["daily"]["morning"]["stories"][0]["title"], "Gold's big week")
        self.assertEqual(out["source"], "claude")
        self.assertEqual(self.prompts[0][1], "sonnet")
        self.assertIn("128450", self.prompts[0][0])  # the data goes to Claude

    def test_morning_waits_up_to_3_minutes_for_the_brief(self):
        self.state = storage.Local(tempfile.mkdtemp())  # no brief today
        slept = []
        stories.run("morning", IST_NOW, self.app, self.state, ask=self.ask(GOOD), sleep=slept.append)
        self.assertEqual(slept, [30] * 6)

    def test_claude_failing_gives_plain_data_stories(self):
        out = stories.run("morning", IST_NOW, self.app, self.state, ask=self.ask(RuntimeError("Claude stopped: limit")))
        saved = storage.get_json(stories.STORIES, store=self.app)
        self.assertEqual(out["source"], "fallback")
        self.assertIn("Claude stopped", out["why"])
        self.assertTrue(saved["daily"]["morning"]["stories"][0]["slides"])

    def test_a_new_day_clears_yesterdays_stories_but_keeps_reviews(self):
        storage.put_json(stories.STORIES, {"daily": {"day": "2026-12-04", "evening": {"stories": [1]}},
                                           "weekly": {"made_on": "2026-12-05", "stories": [2]}}, store=self.app)
        stories.run("morning", IST_NOW, self.app, self.state, ask=self.ask(GOOD))
        saved = storage.get_json(stories.STORIES, store=self.app)
        self.assertNotIn("evening", saved["daily"])
        self.assertEqual(saved["weekly"]["stories"], [2])

    def test_evening_keeps_the_mornings_stories(self):
        stories.run("morning", IST_NOW, self.app, self.state, ask=self.ask(GOOD))
        stories.run("evening", IST_NOW.replace(hour=17, minute=10), self.app, self.state, ask=self.ask(GOOD))
        saved = storage.get_json(stories.STORIES, store=self.app)
        self.assertEqual(set(saved["daily"]), {"day", "morning", "evening"})

    def test_saturday_makes_the_weekly_review_and_monthly_ones_after_a_month_ends(self):
        sat = datetime(2026, 12, 5, 11, 0, tzinfo=stories.IST)  # first Saturday of December: November ended
        out = stories.run("reviews", sat, self.app, self.state, ask=self.ask(GOOD))
        saved = storage.get_json(stories.STORIES, store=self.app)
        self.assertEqual(out["made"], ["weekly", "monthly"])
        self.assertEqual(saved["monthly"]["period"], ["2026-11-01", "2026-11-30"])
        self.assertEqual([m for _, m in self.prompts], ["sonnet", "opus"])


class ReviewsDueTest(unittest.TestCase):
    def test_which_reviews_are_due(self):
        self.assertEqual(stories.reviews_due(date(2026, 12, 12)), ["weekly"])
        self.assertEqual(stories.reviews_due(date(2026, 12, 5)), ["weekly", "monthly"])
        self.assertEqual(stories.reviews_due(date(2027, 1, 2)), ["weekly", "monthly", "quarterly"])

    def test_the_review_periods(self):
        self.assertEqual(stories.period("weekly", date(2026, 12, 12)), (date(2026, 12, 5), date(2026, 12, 11)))
        self.assertEqual(stories.period("monthly", date(2026, 12, 5)), (date(2026, 11, 1), date(2026, 11, 30)))
        self.assertEqual(stories.period("quarterly", date(2027, 1, 2)), (date(2026, 10, 1), date(2026, 12, 31)))


if __name__ == "__main__":
    unittest.main()

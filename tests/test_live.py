"""appdata/live.py: the app's live file during market hours (no Databricks; forecasts are made at 20:05)."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from appdata import live
from core import storage

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 2, 10, 45, tzinfo=IST)  # a Wednesday

REVIEW = {"event": "review", "review_id": "TCS-101500", "symbol": "TCS", "side": "BUY", "entry": 3500.0, "stop": 3480.0,
          "target": 3540.0, "at": "2026-12-02T10:15:00+05:30", "written_at": "2026-12-02T10:15:01"}


class MarketHoursTest(unittest.TestCase):
    def test_runs_only_on_weekdays_from_0915_to_1535(self):
        self.assertTrue(live.in_market(NOW))
        self.assertTrue(live.in_market(NOW.replace(hour=9, minute=15)))
        self.assertFalse(live.in_market(NOW.replace(hour=9, minute=5)))
        self.assertTrue(live.in_market(NOW.replace(hour=15, minute=45)))  # the closing auction ends 15:40, prices by 15:45
        self.assertFalse(live.in_market(NOW.replace(hour=16, minute=0)))
        self.assertFalse(live.in_market(NOW + timedelta(days=3)))  # Saturday


class BuildTest(unittest.TestCase):
    def test_the_live_file(self):
        events = [REVIEW, {"event": "fill", "review_id": "TCS-101500", "symbol": "TCS", "side": "BUY", "qty": 10,
                           "price": 3501.0, "at": "2026-12-02T10:16:00+05:30", "written_at": "2026-12-02T10:16:00"}]
        state = {"balance": 40250.0, "positions": {"TCS": {"qty": 10, "fill_price": 3501.0, "side": "BUY", "stop": 3480.0,
                                                           "target": 3540.0, "opened_at": "2026-12-02T10:16:00+05:30",
                                                           "setup": "VWAP reclaim", "exit_rule": "X4"}}}
        out = live.build(NOW, events, state, {"nifty50": 26100.5, "TCS": 3520.0}, None)
        self.assertEqual(out["updated_at"], "2026-12-02T10:45:00+05:30")
        self.assertEqual(out["indices"], {"nifty50": 26100.5})
        self.assertEqual(out["intraday"]["balance"], 40250.0)
        self.assertEqual(out["intraday"]["positions"][0]["now"], 3520.0)
        self.assertEqual(out["intraday"]["positions"][0]["exit_rule"], "X4")
        self.assertEqual(live.build(NOW, [], {"watchlist": {"TCS": {"reason": "order win", "why": ["news"], "at": "09:13"}}},
                                    {}, None)["intraday"]["watchlist"],
                         [{"symbol": "TCS", "reason": "order win", "why": ["news"], "at": "09:13"}])
        self.assertEqual([e["event"] for e in out["events"]], ["review", "fill"])
        self.assertEqual(out["events"][1]["at_ist"], "2026-12-02T10:16:00+05:30")
        self.assertNotIn("forecasts", out)


class RunTest(unittest.TestCase):
    def setUp(self):
        self.state, self.app = storage.Local(tempfile.mkdtemp()), storage.Local(tempfile.mkdtemp())
        lines = [REVIEW, {"event": "fill", "event_id": "f1", "review_id": "TCS-101500", "symbol": "TCS", "qty": 10, "price": 3501.0}]
        self.state.put("journal/2026-12-02.jsonl", "\n".join(json.dumps(dict(e, event_id=e.get("event_id", "r1"))) for e in lines).encode())
        bars = [{"ts": f"2026-12-01T{9 + (15 + 5 * i) // 60:02d}:{(15 + 5 * i) % 60:02d}:00+05:30", "close": 3400.0 + i} for i in range(75)]
        bars += [{"ts": f"2026-12-02T{9 + (15 + 5 * i) // 60:02d}:{(15 + 5 * i) % 60:02d}:00+05:30", "close": 3490.0 + i} for i in range(18)]
        self.ux = mock.Mock(quotes=lambda keys: {k: {"last_price": 100.0} for k in keys},
                            historical_candles=lambda *a: bars[:75], intraday_candles=lambda *a: bars[75:])

    def go(self, now=NOW):
        with mock.patch.object(live.upstox, "instruments", return_value={"eq": {"TCS": {"key": "NSE_EQ|TCS"}}}):
            return live.run(now, self.state, self.app, ux=self.ux)

    def test_a_taken_trade_is_shown_without_waking_databricks(self):
        with mock.patch.object(live, "sql", create=True) as dbx:
            out = self.go()
        dbx.query.assert_not_called()
        self.assertNotIn("new_forecasts", out)
        saved = storage.get_json(live.LIVE, store=self.app)
        self.assertEqual((saved["indices"]["nifty50"], [e["event"] for e in saved["events"]]), (100.0, ["review", "fill"]))

    def test_todays_telegram_messages_go_in_the_live_file_each_read_once(self):
        storage.put_json("feed/2026-12-02/084102-7.json", {"ts": "2026-12-02T08:41:02+05:30", "id": 7, "text": "🌅 brief",
                                                            "reply_to": None}, store=self.state)
        storage.put_json("feed/2026-12-01/200000-6.json", {"ts": "2026-12-01T20:00:00+05:30", "id": 6, "text": "old"}, store=self.state)
        self.go()
        feed = storage.get_json(live.LIVE, store=self.app)["feed"]
        self.assertEqual([(r["message_id"], r["sent_at"], r["text"]) for r in feed], [(7, "2026-12-02T08:41:02+05:30", "🌅 brief")])
        storage.put_json("feed/2026-12-02/104600-8.json", {"ts": "2026-12-02T10:46:00+05:30", "id": 8, "text": "fill"}, store=self.state)
        reads = []
        real = storage.get_json
        with mock.patch.object(live.storage, "get_json", side_effect=lambda k, *a, **kw: (reads.append(k), real(k, *a, **kw))[1]):
            self.go(NOW + timedelta(minutes=10))
        self.assertNotIn("feed/2026-12-02/084102-7.json", reads)  # already in the live file
        self.assertEqual([r["message_id"] for r in storage.get_json(live.LIVE, store=self.app)["feed"]], [8, 7])  # newest first

    def test_a_feed_failure_still_writes_the_prices(self):
        with mock.patch.object(live, "feed_today", side_effect=RuntimeError("S3 said no")):
            out = self.go()
        self.assertIn("feed", out["failed"])
        self.assertEqual(storage.get_json(live.LIVE, store=self.app)["indices"]["nifty50"], 100.0)

    def test_outside_market_hours_nothing_happens(self):
        self.assertIn("skipped", self.go(NOW.replace(hour=16)))
        self.assertIsNone(storage.get_json(live.LIVE, store=self.app))


if __name__ == "__main__":
    unittest.main()

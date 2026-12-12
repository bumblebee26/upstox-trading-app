"""appdata/live.py: the app's live file and live intraday forecasts during market hours."""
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


class ReadyTest(unittest.TestCase):
    def test_forecast_only_after_the_trade_is_decided(self):  # never before the owner's YES/NO
        self.assertEqual(live.ready([REVIEW], set()), [])
        for decided in ("fill", "skipped", "not_approved", "missed", "expired"):
            got = live.ready([REVIEW, {"event": decided, "review_id": "TCS-101500"}], set())
            self.assertEqual([r["review_id"] for r in got], ["TCS-101500"], decided)

    def test_each_review_is_forecast_once(self):
        self.assertEqual(live.ready([REVIEW, {"event": "fill", "review_id": "TCS-101500"}], {"TCS-101500"}), [])

    def test_a_review_becomes_one_forecast_item(self):
        item = live.items([REVIEW])[0]
        self.assertEqual((item["pool"], item["source"], item["ref"], item["start_price"]), ("intraday", "ai", "TCS-101500", 3500.0))
        self.assertEqual(item["start_at"], "2026-12-02T10:15:00+05:30")


class BuildTest(unittest.TestCase):
    def test_the_live_file(self):
        events = [REVIEW, {"event": "fill", "review_id": "TCS-101500", "symbol": "TCS", "side": "BUY", "qty": 10,
                           "price": 3501.0, "at": "2026-12-02T10:16:00+05:30", "written_at": "2026-12-02T10:16:00"}]
        state = {"balance": 40250.0, "positions": {"TCS": {"qty": 10, "fill_price": 3501.0, "side": "BUY", "stop": 3480.0,
                                                           "target": 3540.0, "opened_at": "2026-12-02T10:16:00+05:30",
                                                           "setup": "VWAP reclaim", "exit_rule": "X4"}}}
        prev = {"day": "2026-12-02", "forecasts": [{"ref": "OLD-1", "step": 1}], "done": ["OLD-1"]}
        new = [{"ref": "TCS-101500", "step": 1}]
        out = live.build(NOW, events, state, {"nifty50": 26100.5, "TCS": 3520.0}, prev, new)
        self.assertEqual(out["updated_at"], "2026-12-02T10:45:00+05:30")
        self.assertEqual(out["indices"], {"nifty50": 26100.5})
        self.assertEqual(out["intraday"]["balance"], 40250.0)
        self.assertEqual(out["intraday"]["positions"][0]["now"], 3520.0)
        self.assertEqual(out["intraday"]["positions"][0]["exit_rule"], "X4")
        self.assertEqual(live.build(NOW, [], {"watchlist": {"TCS": {"reason": "order win", "why": ["news"], "at": "09:13"}}},
                                    {}, None, [])["intraday"]["watchlist"],
                         [{"symbol": "TCS", "reason": "order win", "why": ["news"], "at": "09:13"}])
        self.assertEqual([e["event"] for e in out["events"]], ["review", "fill"])
        self.assertEqual(out["events"][1]["at_ist"], "2026-12-02T10:16:00+05:30")
        self.assertEqual(out["done"], ["OLD-1", "TCS-101500"])
        self.assertEqual(len(out["forecasts"]), 2)

    def test_a_new_day_starts_empty(self):
        out = live.build(NOW, [], {}, {}, {"day": "2026-12-01", "forecasts": [{"ref": "X"}], "done": ["X"]}, [])
        self.assertEqual((out["forecasts"], out["done"]), ([], []))


class MessageTest(unittest.TestCase):
    def test_the_telegram_line(self):
        rows = [{"symbol": "TCS", "step": 1, "x": "2026-12-02T10:20", "forecast": 3501, "lower": 3495, "upper": 3507},
                {"symbol": "TCS", "step": 60, "x": "2026-12-02T15:15", "forecast": 3482.4, "lower": 3455, "upper": 3510}]
        self.assertEqual(live.message(rows), "Forecast for TCS (comparison only): ₹3,482 by 15:15, band ₹3,455–₹3,510")


class RunTest(unittest.TestCase):
    def setUp(self):
        self.state, self.app = storage.Local(tempfile.mkdtemp()), storage.Local(tempfile.mkdtemp())
        lines = [REVIEW, {"event": "fill", "event_id": "f1", "review_id": "TCS-101500", "symbol": "TCS", "qty": 10, "price": 3501.0}]
        self.state.put("journal/2026-12-02.jsonl", "\n".join(json.dumps(dict(e, event_id=e.get("event_id", "r1"))) for e in lines).encode())
        bars = [{"ts": f"2026-12-01T{9 + (15 + 5 * i) // 60:02d}:{(15 + 5 * i) % 60:02d}:00+05:30", "close": 3400.0 + i} for i in range(75)]
        bars += [{"ts": f"2026-12-02T{9 + (15 + 5 * i) // 60:02d}:{(15 + 5 * i) % 60:02d}:00+05:30", "close": 3490.0 + i} for i in range(18)]
        self.ux = mock.Mock(quotes=lambda keys: {k: {"last_price": 100.0} for k in keys},
                            historical_candles=lambda *a: bars[:75], intraday_candles=lambda *a: bars[75:])
        self.sent, self.sql = [], []
        self.tg = mock.Mock(send=lambda text: self.sent.append(text))

    def query(self, text, max_wait=None):
        self.sql.append(text)
        if text.lstrip().startswith("SELECT pool"):
            return [{"ref": "TCS-101500", "symbol": "TCS", "step": 58, "x": "2026-12-02T15:15", "forecast": 3482.0,
                     "lower": 3455.0, "upper": 3510.0}]
        return []

    def go(self, now=NOW):
        with mock.patch.object(live.upstox, "instruments", return_value={"eq": {"TCS": {"key": "NSE_EQ|TCS"}}}):
            return live.run(now, self.state, self.app, query=self.query, ux=self.ux, tg=self.tg)

    def test_a_decided_trade_is_forecast_sent_and_saved_once(self):
        out = self.go()
        self.assertEqual(out["new_forecasts"], 1)
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(any("INSERT INTO upx.gold.forecasts" in q for q in self.sql))
        saved = storage.get_json(live.LIVE, store=self.app)
        self.assertEqual((saved["done"], saved["indices"]["nifty50"]), (["TCS-101500"], 100.0))
        self.sql.clear()
        self.go(NOW + timedelta(minutes=10))  # the next run: nothing new, Databricks not woken
        self.assertEqual((self.sql, len(self.sent)), ([], 1))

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

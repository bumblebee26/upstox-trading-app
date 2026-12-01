"""Rehearsal mode (UPX_REHEARSAL): the real sessions run on live data, but everything they write goes under
rehearsal/ and Telegram is captured, so no real ledger is touched and no proposal reaches the owner."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import storage
from trader import telegram

ROOT = Path(__file__).resolve().parent.parent


class PrefixedTest(unittest.TestCase):
    def test_every_key_lives_under_the_prefix(self):
        base = storage.Local(tempfile.mkdtemp())
        r = storage.Prefixed(base, "rehearsal/")
        r.put("state/intraday.json", b"{}")
        self.assertEqual(base.get("rehearsal/state/intraday.json"), b"{}")
        self.assertIsNone(base.get("state/intraday.json"))  # the real state is never touched
        self.assertEqual(r.get("state/intraday.json"), b"{}")
        self.assertEqual(r.list("state/"), ["state/intraday.json"])
        self.assertTrue(r.claim("claims/2026-12-02-morning"))
        self.assertFalse(r.claim("claims/2026-12-02-morning"))
        self.assertIsNone(base.get("claims/2026-12-02-morning"))

    def test_the_switch_picks_the_store(self):
        with mock.patch.dict(os.environ, {"UPX_REHEARSAL": "1", "UPX_DATA_DIR": tempfile.mkdtemp()}), \
                mock.patch.object(storage, "_backend", None):
            self.assertIsInstance(storage.backend(), storage.Prefixed)
            self.assertTrue(storage.rehearsal())
        with mock.patch.dict(os.environ, {"UPX_REHEARSAL": "", "UPX_DATA_DIR": tempfile.mkdtemp()}), \
                mock.patch.object(storage, "_backend", None):
            self.assertIsInstance(storage.backend(), storage.Local)
            self.assertFalse(storage.rehearsal())


class TelegramTest(unittest.TestCase):
    def setUp(self):
        self.store = storage.Prefixed(storage.Local(tempfile.mkdtemp()), "rehearsal/")
        env = mock.patch.dict(os.environ, {"UPX_REHEARSAL": "1"})
        env.start()
        self.addCleanup(env.stop)
        b = mock.patch.object(storage, "_backend", self.store)
        b.start()
        self.addCleanup(b.stop)
        self.api = mock.patch.object(telegram, "_api", side_effect=AssertionError("nothing may reach Telegram"))
        self.api.start()
        self.addCleanup(self.api.stop)

    def test_messages_are_captured_not_sent(self):
        a = telegram.send("Proposal: BUY TCS", buttons=[[("YES", "y")]])
        b = telegram.send("Exit TCS", reply_to=a)
        telegram.edit(a, "Proposal: BUY TCS, placed")
        telegram.answer_button("cb1")
        self.assertNotEqual(a, b)
        logged = [json.loads(self.store.get(k)) for k in self.store.list("telegram-log/")]
        self.assertEqual([m["kind"] for m in logged], ["send", "send", "edit"])
        self.assertEqual(logged[0]["text"], "Proposal: BUY TCS")

    def test_no_updates_come_in(self):
        with mock.patch.object(telegram.time, "sleep") as slept:
            self.assertEqual(telegram.poll(7, wait=5), ([], 7))
        slept.assert_called_once_with(5)  # keeps the session's pace

    def test_notify_reaches_the_owner_marked_as_a_rehearsal(self):
        self.api.stop()
        with mock.patch.object(telegram, "_api", return_value={"message_id": 9}) as api, \
                mock.patch.object(telegram, "_chat_id", return_value="1"):
            telegram.notify("Morning: 2 proposals")
        self.assertEqual(api.call_args.kwargs["text"], "Rehearsal: Morning: 2 proposals")
        self.api.start()


class SummaryTest(unittest.TestCase):
    def test_the_session_summary(self):
        from scripts import rehearsal_report
        events = [{"event": "review", "symbol": "TCS"}, {"event": "review", "symbol": "INFY"},
                  {"event": "fill", "symbol": "TCS"}, {"event": "exit", "symbol": "TCS", "net_rs": 412.5},
                  {"event": "skipped", "symbol": "INFY"}, {"event": "pass", "symbol": "SBIN"},
                  {"event": "blocked_by_risk_gate", "symbol": "HAL"}]
        text = rehearsal_report.summary("morning", events, captured=6)
        self.assertEqual(text, "morning session, nothing real placed: 2 proposals, 1 would-be trade, 1 closed "
                               "(+₹412.50), 1 skipped, 1 passed, 1 blocked by the risk gate; 6 Telegram messages kept "
                               "in the log.")

    def test_a_pool_summary(self):
        from scripts import rehearsal_report
        events = [{"event": "decision", "final": {"buys": [{"symbol": "HAL"}], "sells": [{"symbol": "ITC"}]}},
                  {"event": "fill", "symbol": "HAL"}]
        self.assertEqual(rehearsal_report.summary("swing", events, captured=2),
                         "swing pool, nothing real placed: plan buy HAL, sell ITC; 1 would-be trade; "
                         "2 Telegram messages kept in the log.")


class UntilGoLiveTest(unittest.TestCase):
    def test_both_trading_workflows_rehearse(self):  # remove at go-live (fresh start, Mon 7 Dec)
        for wf in ("trading-session.yml", "pools.yml"):
            self.assertIn('UPX_REHEARSAL: "1"', (ROOT / ".github/workflows" / wf).read_text(), wf)


if __name__ == "__main__":
    unittest.main()


class ShowRehearsalTest(unittest.TestCase):
    """Until go-live the app, the live file, the forecasts and the lakehouse show the rehearsals (owner, 2 Dec)."""

    def setUp(self):
        self.base = storage.Local(tempfile.mkdtemp())
        self.base.put("state/intraday.json", b'{"day": "2026-12-02", "balance": 1}')  # the old test ledger
        self.base.put("rehearsal/state/intraday.json", b'{"day": "2026-12-02", "balance": 2}')
        self.base.put("rehearsal/journal/2026-12-02.jsonl", b'{"event": "review"}\n')

    def test_the_switch_picks_where_trading_state_is_read(self):
        with mock.patch.dict(os.environ, {"UPX_SHOW_REHEARSAL": "1"}):
            self.assertEqual(storage.get_json("state/intraday.json", store=storage.trading(self.base))["balance"], 2)
            self.assertTrue(storage.showing_rehearsal())
        with mock.patch.dict(os.environ, {"UPX_SHOW_REHEARSAL": ""}):
            self.assertIs(storage.trading(self.base), self.base)
            self.assertFalse(storage.showing_rehearsal())

    def test_the_lakehouse_loads_the_rehearsal_journal_and_ledgers(self):
        from datetime import date
        from lakehouse import sync
        with mock.patch.dict(os.environ, {"UPX_SHOW_REHEARSAL": "1"}):
            out = sync.landing_files(self.base, date(2026, 12, 2), back_days=0)
        self.assertIn("journal/2026-12-02.jsonl", out)
        self.assertIn(b'"balance": 2', out["pools/2026-12-02-intraday.jsonl"])

    def test_the_jobs_that_show_it_say_so_until_go_live(self):  # remove at go-live, with UPX_REHEARSAL
        for wf in ("lakehouse.yml", "live.yml"):
            self.assertIn('UPX_SHOW_REHEARSAL: "1"', (ROOT / ".github/workflows" / wf).read_text(), wf)

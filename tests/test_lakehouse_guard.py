"""lakehouse.guard: stop calling Databricks for the day when it keeps failing the same way."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from core import storage
from lakehouse import guard


class Tg:
    def __init__(self):
        self.sent = []

    def send(self, text, **kw):
        self.sent.append(text)


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.store, self.tg = storage.Local(tempfile.mkdtemp()), Tg()

    def test_the_quota_message_stops_the_day_at_once(self):
        msg = "Update 092d81 is FAILED.: Failed to create a cluster: RESOURCE_EXHAUSTED: Cannot create the resource"
        self.assertTrue(guard.failed(self.store, "2026-12-14", msg, self.tg))
        self.assertIn("RESOURCE_EXHAUSTED", guard.stopped(self.store, "2026-12-14"))
        self.assertIn("free daily compute ran out", self.tg.sent[0])
        guard.failed(self.store, "2026-12-14", msg, self.tg)
        self.assertEqual(len(self.tg.sent), 1)  # one message a day
        self.assertIsNone(guard.stopped(self.store, "2026-12-15"))  # a new day tries again

    def test_the_same_other_failure_twice_stops_it(self):
        self.assertFalse(guard.failed(self.store, "2026-12-14", "Update a548e1 FAILED: table x missing", self.tg))
        self.assertIsNone(guard.stopped(self.store, "2026-12-14"))
        self.assertTrue(guard.failed(self.store, "2026-12-14", "Update 4d2c59 FAILED: table x missing", self.tg))
        self.assertIn("same failure twice", self.tg.sent[0])

    def test_any_other_failure_stops_only_until_the_next_load(self):
        # 21 Dec: one warehouse hiccup at 08:50 ("could not be processed by the warehouse", twice in one run) kept
        # every later load off Databricks all day. Loads are at least 70 minutes apart, so a 60-minute pause skips
        # only the rest of the load that failed.
        t = datetime(2026, 12, 21, 3, 21, tzinfo=timezone.utc)
        msg = "HTTP 400: The request could not be processed by the warehouse."
        guard.failed(self.store, "2026-12-21", msg, self.tg, now=t)
        self.assertTrue(guard.failed(self.store, "2026-12-21", msg, self.tg, now=t))
        self.assertIn("paused for an hour", self.tg.sent[0])
        self.assertTrue(guard.stopped(self.store, "2026-12-21", now=t + timedelta(minutes=59)))
        later = t + timedelta(minutes=61)
        self.assertIsNone(guard.stopped(self.store, "2026-12-21", now=later))
        self.assertFalse(guard.failed(self.store, "2026-12-21", msg, self.tg, now=later))  # counts afresh

    def test_the_quota_stop_does_not_expire_within_the_day(self):
        t = datetime(2026, 12, 14, 5, 0, tzinfo=timezone.utc)
        guard.failed(self.store, "2026-12-14", "RESOURCE_EXHAUSTED", self.tg, now=t)
        self.assertTrue(guard.stopped(self.store, "2026-12-14", now=t + timedelta(hours=10)))

    def test_different_failures_or_a_success_do_not_stop_it(self):
        guard.failed(self.store, "2026-12-14", "timeout", self.tg)
        self.assertFalse(guard.failed(self.store, "2026-12-14", "table x missing", self.tg))
        guard.ok(self.store)
        self.assertFalse(guard.failed(self.store, "2026-12-14", "table x missing", self.tg))
        self.assertEqual(self.tg.sent, [])

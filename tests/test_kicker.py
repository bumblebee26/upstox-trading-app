"""lambdas.kicker: starts a GitHub workflow on schedule (the AWS kicker; GitHub's own cron can run hours late)."""
import json
import re
import unittest
from pathlib import Path
from unittest import mock

from core import ssm
from lambdas import kicker


class KickerTest(unittest.TestCase):
    def setUp(self):
        ssm._cache[kicker.TOKEN_PARAM] = "ghp_TEST"
        self.addCleanup(ssm._cache.clear)

    def test_dispatches_the_workflow_on_main_with_inputs(self):
        with mock.patch.object(kicker.http, "request", return_value=b"") as req:
            out = kicker.handler({"workflow": "trading-session.yml", "inputs": {"phase": "morning"}}, None)
        (method, url), kw = req.call_args
        self.assertEqual(method, "POST")
        self.assertEqual(url, "https://api.github.com/repos/bumblebee26/upstox-trading-app/actions/workflows/"
                              "trading-session.yml/dispatches")
        self.assertEqual(json.loads(kw["data"]), {"ref": "main", "inputs": {"phase": "morning"}})
        self.assertEqual(kw["headers"]["Authorization"], "Bearer ghp_TEST")
        self.assertNotIn("ghp_TEST", kw["log_url"])
        self.assertEqual(out, {"dispatched": "trading-session.yml", "inputs": {"phase": "morning"}})

    def test_a_failed_start_is_told_on_telegram_and_still_fails(self):
        sent = []
        with mock.patch.object(kicker.http, "request", side_effect=RuntimeError("GitHub said 500")), \
                mock.patch.object(kicker.time, "sleep"), \
                mock.patch.object(kicker.telegram, "send", side_effect=lambda text, **k: sent.append(text)):
            with self.assertRaises(RuntimeError):
                kicker.handler({"workflow": "shadows.yml", "inputs": {}}, None)
        self.assertIn("could not start shadows.yml", sent[0])

    def test_an_error_reply_is_silent_if_the_run_started_anyway(self):
        # 15 Dec: GitHub answered HTTP 500 three times but still started stories.yml, so the alert was false
        now = kicker._now()
        runs = {"workflow_runs": [{"created_at": (now - kicker.timedelta(seconds=40)).strftime("%Y-%m-%dT%H:%M:%SZ")}]}

        def req(method, url, **kw):
            if method == "POST":
                raise RuntimeError("HTTP 500")
            self.assertIn("stories.yml/runs?event=workflow_dispatch", url)
            return json.dumps(runs).encode()
        with mock.patch.object(kicker.http, "request", side_effect=req), mock.patch.object(kicker.time, "sleep"), \
                mock.patch.object(kicker.telegram, "send") as send:
            out = kicker.handler({"workflow": "stories.yml", "inputs": {"kind": "evening"}}, None)
        send.assert_not_called()
        self.assertEqual(out, {"dispatched": "stories.yml", "inputs": {"kind": "evening"}, "after_error": "HTTP 500"})

    def test_an_old_run_does_not_count(self):
        old = (kicker._now() - kicker.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")

        def req(method, url, **kw):
            if method == "POST":
                raise RuntimeError("HTTP 500")
            return json.dumps({"workflow_runs": [{"created_at": old}]}).encode()
        sent = []
        with mock.patch.object(kicker.http, "request", side_effect=req), mock.patch.object(kicker.time, "sleep"), \
                mock.patch.object(kicker.telegram, "send", side_effect=lambda text, **k: sent.append(text)):
            with self.assertRaises(RuntimeError):
                kicker.handler({"workflow": "stories.yml", "inputs": {}}, None)
        self.assertIn("could not start stories.yml", sent[0])

    def test_only_known_workflows(self):
        with mock.patch.object(kicker.http, "request") as req:
            with self.assertRaises(ValueError):
                kicker.handler({"workflow": "anything-else.yml"}, None)
        req.assert_not_called()

    def test_every_scheduled_workflow_is_allowed(self):
        # live.yml and backfill.yml were scheduled but not allowed, so the kicker refused them (2 Dec)
        tf = (Path(__file__).resolve().parent.parent / "infra" / "aws" / "kicker.tf").read_text()
        scheduled = set(re.findall(r'"([\w-]+\.yml)"', tf))
        self.assertIn("live.yml", scheduled)
        self.assertNotIn("backfill.yml", scheduled)  # run by hand only (owner, 18 Dec)
        self.assertEqual(scheduled - kicker.WORKFLOWS, set())


if __name__ == "__main__":
    unittest.main()

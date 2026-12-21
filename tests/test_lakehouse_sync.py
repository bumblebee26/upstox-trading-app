"""lakehouse.sync: the state bucket's files as JSON lines in the Databricks landing volume, only when changed."""
import json
import tempfile
import unittest
from datetime import date

from core import storage
from lakehouse import sync

DAY = "2026-12-14"


def lines(body):
    return [json.loads(x) for x in body.decode().splitlines()]


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.store = storage.Local(tempfile.mkdtemp())
        s = self.store
        s.put(f"journal/{DAY}.jsonl", b'{"event": "fill", "event_id": "a"}\n{"event": "exit", "event_id": "b"}\n')
        s.put(f"journal/{DAY}-swing.jsonl", b'{"event": "decision", "event_id": "c"}\n')
        storage.put_json(f"feed/{DAY}/101500-7.json", {"ts": f"{DAY}T10:15:00", "id": 7, "text": "hi"}, store=s)
        storage.put_json(f"shadows/intraday/{DAY}.json", {"day": DAY, "variants": {
            "E01-X1": {"trades": [{"symbol": "ABC", "net_rs": 12.5}], "net_rs": 12.5}, "E02-X1": {"trades": []}}}, store=s)
        storage.put_json("shadows/families.json", {"day": DAY, "rows": [{"variant": "S03", "status": "too early"}]}, store=s)
        storage.put_json("shadows/ledgers.json", {"day": DAY, "ledgers": {"S03": {
            "capital": 60000.0, "cash": 1000.0, "holdings": {"X": {"qty": 5, "entry": 10.0, "last": 11.0}}, "closed": [{}], "equity": [[DAY, 60500.0]]}}},
            store=s)
        storage.put_json("state/intraday.json", {"pool": "intraday", "day": DAY, "balance": 40100.0,
                                                 "starting_capital": 40000, "realized_today": 100.0, "positions": {}},
                         store=s)
        storage.put_json("state/swing.json", {"pool": "swing", "day": DAY, "balance": 60000.0, "value": 60450.0,
                                              "value_day": DAY, "starting_capital": 60000, "realized_today": 0.0,
                                              "positions": {"ABC": {}}}, store=s)
        storage.put_json(f"nse/{DAY}/bhav.json", {"ABC": {"close": 10.0, "deliv_pct": 55.0}}, store=s)
        storage.put_json(f"nse/{DAY}/bulk.json", [{"symbol": "ABC", "side": "BUY"}], store=s)

    def test_files_become_json_lines(self):
        out = sync.landing_files(self.store, date(2026, 12, 14), back_days=0)
        self.assertEqual(len(lines(out[f"journal/{DAY}.jsonl"])), 2)
        self.assertIn(f"journal/{DAY}-swing.jsonl", out)
        self.assertEqual(lines(out[f"feed/{DAY}.jsonl"])[0]["text"], "hi")
        self.assertEqual(lines(out[f"shadow_trades/{DAY}.jsonl"]), [{"day": DAY, "variant": "E01-X1", "symbol": "ABC",
                                                                      "net_rs": 12.5}])
        self.assertEqual(lines(out[f"shadow_status/{DAY}.jsonl"])[0], {"day": DAY, "variant": "S03", "status": "too early"})
        led = lines(out[f"shadow_ledgers/{DAY}.jsonl"])[0]
        self.assertEqual((led["id"], led["value"], led["holdings"], led["closed"]), ("S03", 60500.0, 1, 1))
        self.assertEqual(led["stocks"], [{"symbol": "X", "qty": 5, "entry": 10.0, "last": 11.0}])
        self.assertEqual(lines(out[f"pools/{DAY}-intraday.jsonl"])[0]["balance"], 40100.0)
        self.assertIsNone(lines(out[f"pools/{DAY}-intraday.jsonl"])[0]["value"])  # intraday holds nothing overnight
        self.assertEqual(lines(out[f"pools/{DAY}-swing.jsonl"])[0]["value"], 60450.0)
        self.assertEqual(lines(out[f"nse_bhav/{DAY}.jsonl"]), [{"day": DAY, "symbol": "ABC", "close": 10.0, "deliv_pct": 55.0}])
        self.assertEqual(lines(out[f"nse_deals/{DAY}-bulk.jsonl"])[0]["kind"], "bulk")

    def test_uploads_only_what_changed(self):
        sent = []
        put = lambda path, body: sent.append(path)  # noqa: E731
        sync.run(date(2026, 12, 14), store=self.store, put=put, back_days=0)
        first = len(sent)
        self.assertGreater(first, 5)
        self.assertTrue(all(p.startswith("/Volumes/upx/bronze/landing/") for p in sent))
        sync.run(date(2026, 12, 14), store=self.store, put=put, back_days=0)
        self.assertEqual(len(sent), first)  # nothing new
        self.store.put(f"journal/{DAY}.jsonl", b'{"event": "fill", "event_id": "a"}\n')
        sync.run(date(2026, 12, 14), store=self.store, put=put, back_days=0)
        self.assertEqual(sent[first:], [f"/Volumes/upx/bronze/landing/journal/{DAY}.jsonl"])

    def test_a_failed_upload_is_tried_again_next_time(self):
        def broken(path, body):
            raise RuntimeError("Databricks said 503")
        with self.assertRaises(RuntimeError):
            sync.run(date(2026, 12, 14), store=self.store, put=broken, back_days=0)
        sent = []
        sync.run(date(2026, 12, 14), store=self.store, put=lambda p, b: sent.append(p), back_days=0)
        self.assertGreater(len(sent), 5)


class DueTest(unittest.TestCase):
    def test_each_pipeline_runs_only_for_its_own_new_files(self):
        self.assertEqual(sync.pipeline_of("journal/2026-12-14.jsonl"), "trading")
        self.assertEqual(sync.pipeline_of("shadow_status/2026-12-14.jsonl"), "shadows")
        self.assertEqual(sync.pipeline_of("nse_bhav/2026-12-14.jsonl"), "market")
        pending = sync.mark_pending({}, ["journal/2026-12-14.jsonl", "feed/2026-12-14.jsonl"])
        self.assertEqual(pending, {"trading": True})
        self.assertEqual(sync.due(pending, ["shadows"]), [])        # nothing new for shadows
        self.assertEqual(sync.due(pending, ["trading"]), ["trading"])
        self.assertEqual(sync.due({}, ["market"], force=True), ["market"])


class BusyTest(unittest.TestCase):
    def test_waits_for_a_run_already_going_then_starts(self):
        import os
        from unittest import mock
        posts, states = [], iter(["RUNNING", "IDLE"])

        def fake(method, url, **kw):
            if "pipelines?" in url:
                return json.dumps({"statuses": [{"name": "upx-trading", "pipeline_id": "p1"}]}).encode()
            if method == "POST":
                posts.append(url)
                if len(posts) == 1:
                    raise RuntimeError('HTTP 409 from POST databricks start update: b\'{"error_code":'
                                       '"INVALID_STATE_TRANSITION","reason":"ACTIVE_UPDATE_EXISTS_FOR_PIPELINE"}\'')
                return b'{"update_id": "u2"}'
            return json.dumps({"state": next(states)}).encode()

        with mock.patch.dict(os.environ, {"DATABRICKS_HOST": "https://h", "DATABRICKS_TOKEN": "t"}), \
                mock.patch.object(sync.http, "request", side_effect=fake):
            self.assertEqual(sync.start_pipeline("trading", sleep=lambda s: None), ("p1", "u2"))
        self.assertEqual(len(posts), 2)


class AttachTest(unittest.TestCase):
    def test_follows_a_run_already_going_instead_of_starting_another(self):
        import os
        from unittest import mock
        from lakehouse import jobs
        calls = []

        def fake(method, url, **kw):
            calls.append((method, url))
            if "/jobs/list" in url:
                return json.dumps({"jobs": [{"job_id": 7, "settings": {"name": "upx-history-copy"}}]}).encode()
            if "/runs/list" in url:
                return b'{"runs": [{"run_id": 55}]}'
            if "/runs/get-output" in url:
                return b'{"logs": "done"}'
            return json.dumps({"state": {"life_cycle_state": "TERMINATED", "result_state": "SUCCESS"},
                               "tasks": [{"run_id": 56}]}).encode()

        with mock.patch.dict(os.environ, {"DATABRICKS_HOST": "https://h", "DATABRICKS_TOKEN": "t"}), \
                mock.patch.object(jobs.http, "request", side_effect=fake):
            self.assertEqual(jobs.run("upx-history-copy", sleep=lambda s: None)[0], "SUCCESS")
        self.assertFalse([u for m, u in calls if "run-now" in u])
        self.assertIn(("GET", "https://h/api/2.1/jobs/runs/get?run_id=55"), calls)


class WaitTest(unittest.TestCase):
    def test_waits_for_the_update_and_reports_errors(self):
        import os
        from unittest import mock
        states = iter(["RUNNING", "FAILED"])

        def fake(method, url, **kw):
            if "/events" in url:
                return json.dumps({"events": [{"level": "ERROR", "message": "Flow 'trades' failed",
                                               "error": {"exceptions": [{"message": "column x not found"}]}}]}).encode()
            return json.dumps({"update": {"state": next(states)}}).encode()

        with mock.patch.dict(os.environ, {"DATABRICKS_HOST": "https://h", "DATABRICKS_TOKEN": "t"}), \
                mock.patch.object(sync.http, "request", side_effect=fake):
            state, errors = sync.wait("p1", "u1", sleep=lambda s: None)
        self.assertEqual(state, "FAILED")
        self.assertIn("column x not found", errors[0])


class JobTest(unittest.TestCase):
    def test_runs_a_job_by_name_and_returns_its_output(self):
        import os
        from unittest import mock
        from lakehouse import jobs
        calls, states = [], iter(["RUNNING", "TERMINATED"])

        def fake(method, url, **kw):
            calls.append((method, url))
            if "/jobs/list" in url:
                return json.dumps({"jobs": [{"job_id": 7, "settings": {"name": "upx-history-copy"}}]}).encode()
            if "/runs/list" in url:
                return b'{"runs": []}'
            if "/run-now" in url:
                return b'{"run_id": 70}'
            if "/runs/get-output" in url:
                return b'{"logs": "source nse copied"}'
            return json.dumps({"state": {"life_cycle_state": next(states), "result_state": "SUCCESS"},
                               "tasks": [{"run_id": 71}]}).encode()

        with mock.patch.dict(os.environ, {"DATABRICKS_HOST": "https://h", "DATABRICKS_TOKEN": "t"}), \
                mock.patch.object(jobs.http, "request", side_effect=fake):
            result, logs = jobs.run("upx-history-copy", sleep=lambda s: None)
        self.assertEqual(result, "SUCCESS")
        self.assertIn("nse", logs)
        self.assertIn(("POST", "https://h/api/2.1/jobs/run-now"), calls)


if __name__ == "__main__":
    unittest.main()


class PipelinesTest(unittest.TestCase):
    """14 Dec: a quota failure (for the day), or the same failure twice (for an hour), stops Databricks starts."""

    def setUp(self):
        self.store = storage.Local(tempfile.mkdtemp())
        storage.put_json(sync.MANIFEST, {"_pending": {"trading": True, "shadows": True, "market": True}}, store=self.store)
        self.started = []

    def go(self, result):
        def start(short):
            self.started.append(short)
            return "p", short
        return sync.pipelines(self.store, date(2026, 12, 14), ["trading", "shadows", "market"], start=start,
                              wait_for=lambda pid, uid: result(uid))

    def test_the_same_failure_twice_stops_later_starts(self):
        fail = lambda short: ("FAILED", [f"Update {short}0a1b2c FAILED: table x missing"])  # noqa: E731
        self.assertEqual(self.go(fail), {"trading": "FAILED"})  # stops at the first failure, as before
        self.assertTrue(storage.get_json(sync.MANIFEST, store=self.store)["_pending"]["trading"])  # tried next time
        self.go(fail)  # the same message again: stopped for the day
        self.started.clear()
        self.assertEqual(self.go(fail), {})
        self.assertEqual(self.started, [])

    def test_the_quota_message_stops_the_rest_and_later_starts(self):
        out = self.go(lambda short: ("FAILED", ["RESOURCE_EXHAUSTED: Cannot create the resource"]))
        self.assertEqual((out, self.started), ({"trading": "FAILED"}, ["trading"]))
        self.started.clear()
        self.assertEqual(self.go(lambda short: ("COMPLETED", [])), {})  # the 20:05 start: nothing tried
        self.assertEqual(self.started, [])

"""scripts/fresh_start.py: the one-off fresh start (owner's Plan B, Mon 7 Dec)."""
import json
import os
import tempfile
import unittest
from unittest import mock

from core import storage
from lakehouse import sync
from scripts import fresh_start as fs

KEEP = ["feed/2026-12-04/0001.json", "nse/2026-12-04/bhav.csv", "history/x.csv", "universe/nifty500.csv"]
GO = ["journal/2026-11-27.jsonl", "journal/2026-12-04-swing.jsonl", "transcripts/2026-11-27-morning.jsonl",
      "state/intraday.json", "state/track.json", "shadows/ledgers.json", "shadows/intraday/2026-12-04.json",
      "claims/2026-12-04-morning", "rehearsal/state/intraday.json", "lakehouse/manifest.json"]


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.store = storage.Local(tempfile.mkdtemp())
        for k in KEEP + GO:
            self.store.put(k, k.encode())

    def test_only_the_test_state_is_chosen(self):
        self.assertEqual(fs.to_archive(self.store), sorted(GO))

    def test_real_only_keeps_the_shadows_and_the_manifest(self):
        chosen = fs.to_archive(self.store, real_only=True)
        self.assertEqual(chosen, sorted(k for k in GO if k.split("/")[0] in ("journal", "transcripts", "state", "claims")))
        self.assertNotIn("shadows/ledgers.json", chosen)
        self.assertNotIn("lakehouse/manifest.json", chosen)

    def test_each_key_is_copied_and_checked_before_it_is_deleted(self):
        done = fs.archive(self.store, "2026-12-07", fs.to_archive(self.store))
        self.assertEqual(done, len(GO))
        for k in GO:
            self.assertIsNone(self.store.get(k))
            self.assertEqual(self.store.get(f"archive/2026-12-07/{k}"), k.encode())
        for k in KEEP:
            self.assertEqual(self.store.get(k), k.encode())  # feed, NSE and history stay

    def test_a_copy_that_does_not_match_stops_before_deleting(self):
        bad = mock.Mock(wraps=self.store)
        bad.get.side_effect = lambda k: b"other" if k.startswith("archive/") else self.store.get(k)
        with self.assertRaises(RuntimeError):
            fs.archive(bad, "2026-12-07", ["state/intraday.json"])
        self.assertEqual(self.store.get("state/intraday.json"), b"state/intraday.json")


class LandingTest(unittest.TestCase):
    def test_only_the_trading_and_shadow_files_are_deleted(self):
        listed = {"journal": ["2026-11-27.jsonl", "2026-12-04.jsonl"], "pools": ["2026-11-27-intraday.jsonl"],
                  "shadow_trades": [], "shadow_status": ["2026-12-04.jsonl"], "shadow_ledgers": []}
        deleted = []

        def fake(method, url, **kw):
            if method == "GET":
                folder = url.split("/landing/")[1].split("?")[0]
                return json.dumps({"contents": [{"path": f"{sync.VOLUME}/{folder}/{n}", "is_directory": False}
                                                for n in listed[folder]]}).encode()
            deleted.append(url.split("/api/2.0/fs/files")[1])
            return b""

        with mock.patch.dict(os.environ, {"DATABRICKS_HOST": "https://h", "DATABRICKS_TOKEN": "t"}), \
                mock.patch.object(fs.http, "request", side_effect=fake):
            files = fs.landing()
            self.assertEqual(len(files), 4)
            fs.clear_landing(files)
        self.assertEqual(sorted(deleted), sorted(f"{sync.VOLUME}/{f}/{n}" for f, ns in listed.items() for n in ns))
        self.assertFalse(any("/feed/" in d or "/nse_" in d for d in deleted))


class FullRefreshTest(unittest.TestCase):
    def test_a_full_refresh_asks_for_it(self):
        bodies = []

        def fake(method, url, data=None, **kw):
            if "pipelines?" in url:
                return json.dumps({"statuses": [{"name": "upx-trading", "pipeline_id": "p1"}]}).encode()
            bodies.append(json.loads(data))
            return b'{"update_id": "u1"}'

        with mock.patch.dict(os.environ, {"DATABRICKS_HOST": "https://h", "DATABRICKS_TOKEN": "t"}), \
                mock.patch.object(sync.http, "request", side_effect=fake):
            sync.start_pipeline("trading", full_refresh=True)
            sync.start_pipeline("trading")
        self.assertEqual(bodies, [{"full_refresh": True}, {}])


if __name__ == "__main__":
    unittest.main()

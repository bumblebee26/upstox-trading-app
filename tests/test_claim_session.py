import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone

from scripts.claim_session import outside


class WindowTest(unittest.TestCase):
    """A run started late by GitHub's backup cron must not run outside its window (owner, 1 Dec)."""

    def test_inside_the_window_runs(self):
        self.assertFalse(outside("08:30-09:15", datetime(2026, 12, 1, 8, 41)))
        self.assertFalse(outside("08:30-09:15", datetime(2026, 12, 1, 9, 15)))

    def test_hours_late_is_skipped(self):  # 30 Nov: the 08:40 brief backup started at 18:56
        self.assertTrue(outside("08:30-09:15", datetime(2026, 11, 30, 18, 56)))

    def test_after_midnight_is_skipped(self):  # a 16:10 backup 10 hours late lands on the next day
        self.assertTrue(outside("16:00-23:30", datetime(2026, 12, 2, 2, 10)))

    def test_no_window_always_runs(self):  # the AWS kicker and manual starts pass no window
        self.assertFalse(outside(None, datetime(2026, 12, 2, 2, 10)))


    def test_a_late_backup_exits_as_skipped_not_failed(self):
        # Exit code 3 means "not running today" (the workflow shows the run as skipped, not failed); any other
        # non-zero code is a real error.
        later = datetime.now(timezone(timedelta(hours=5, minutes=30))) + timedelta(hours=2)
        window = f"{later:%H:%M}-{later:%H:%M}"
        done = subprocess.run([sys.executable, "scripts/claim_session.py", "morning", "--window", window],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()

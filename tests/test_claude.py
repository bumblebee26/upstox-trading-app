"""trader.claude: one Claude call, with the reason when it fails."""
import subprocess
import unittest
from unittest import mock

from trader import claude


class RunClaudeTest(unittest.TestCase):
    def test_a_failed_claude_call_says_why(self):
        # the pools job's alert reads this (2 Dec: the 5-hour usage limit)
        done = subprocess.CompletedProcess([], 1, stdout="You've hit your 5-hour limit · resets 7:40am (UTC)\n", stderr="")
        with mock.patch.object(claude.subprocess, "run", return_value=done):
            with self.assertRaisesRegex(RuntimeError, "Claude stopped: You've hit your 5-hour limit · resets 7:40am"):
                claude.run_claude("hi", timeout=5)


if __name__ == "__main__":
    unittest.main()

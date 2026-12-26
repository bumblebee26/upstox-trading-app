"""trader.claude: one Claude call, with the reason when it fails."""
import os
import subprocess
import tempfile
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

    def test_a_very_long_prompt_reaches_claude_whole(self):
        # 26 Dec: the first lessons run died because Linux caps one command argument at 128 KB
        with tempfile.TemporaryDirectory() as box:
            fake = os.path.join(box, "claude")
            with open(fake, "w") as f:
                f.write("#!/bin/sh\nwc -c\n")  # answers with the length of what it was sent
            os.chmod(fake, 0o755)
            with mock.patch.dict(os.environ, {"PATH": box + os.pathsep + os.environ["PATH"]}):
                self.assertEqual(claude.run_claude("x" * 1_000_000, timeout=20).strip(), "1000000")


if __name__ == "__main__":
    unittest.main()

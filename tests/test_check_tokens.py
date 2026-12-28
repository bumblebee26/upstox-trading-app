"""scripts.check_tokens: warn a week before a token expires; never show a token (28 Dec: an expired one stopped every job)."""
import base64
import json
import tempfile
import unittest
from datetime import date
from unittest import mock

from core import storage
from scripts import check_tokens as ct

DAY = date(2026, 12, 28)


def jwt(claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"head.{body}.sign"


class CheckTokens(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = storage.Local(tmp.name)

    def messages(self, checks, day=DAY):
        sent = []
        ct.run(day, checks, self.store, sent.append)
        return sent

    def test_warns_from_7_days_before_to_the_day_itself(self):
        for expires, warned in ((date(2027, 1, 5), False), (date(2027, 1, 4), True), (DAY, True)):
            self.store.delete(f"claims/{DAY}-tokens")
            sent = self.messages([("The X token", "Renew it.", lambda e=expires: e)])
            self.assertEqual(bool(sent), warned, expires)
        self.assertIn("The X token expires on 28 Dec (today). Renew it.", sent[0])

    def test_no_expiry_date_says_nothing(self):
        self.assertEqual(self.messages([("X", "", lambda: None)]), [])

    def test_one_failed_check_is_reported_and_the_others_still_run(self):
        def broken():
            raise RuntimeError("HTTP 401")
        sent, = self.messages([("X", "", broken), ("Y", "", lambda: DAY)])
        self.assertIn("X: could not check when it expires (HTTP 401)", sent)
        self.assertIn("Y expires on 28 Dec", sent)

    def test_once_a_day(self):
        checks = [("X", "", lambda: DAY)]
        self.assertEqual([len(self.messages(checks)), len(self.messages(checks))], [1, 0])

    def test_github_reads_the_date_in_the_reply(self):
        for header, want in (("2027-01-27 06:25:00 UTC", date(2027, 1, 27)), (None, None)):
            reply = mock.MagicMock()
            reply.__enter__.return_value.headers = {ct.GITHUB_HEADER: header} if header else {}
            with mock.patch.object(ct.ssm, "get", return_value="t"), \
                 mock.patch.object(ct.urllib.request, "urlopen", return_value=reply):
                self.assertEqual(ct.github(), want)

    def test_upstox_reads_the_date_inside_the_token_in_india_time(self):
        with mock.patch.object(ct.ssm, "get", return_value=jwt({"exp": 1798655400})):  # 30 Dec 18:30 UTC
            self.assertEqual(ct.upstox_token(), date(2026, 12, 31))

    def test_databricks_reads_the_date_the_owner_saved(self):
        for saved, want in (("2027-11-27", date(2027, 11, 27)), ("2027-11-27 01:45:47 IST", date(2027, 11, 27)),
                            ("never", None)):
            with mock.patch.dict(ct.os.environ, {"DATABRICKS_TOKEN_EXPIRES": saved}):
                self.assertEqual(ct.databricks(), want)

    def test_a_missing_databricks_date_says_what_to_add(self):
        for saved in ("", "27 Nov"):
            with mock.patch.dict(ct.os.environ, {"DATABRICKS_TOKEN_EXPIRES": saved}):
                self.store.delete(f"claims/{DAY}-tokens")
                sent, = self.messages([("The Databricks token", "", ct.databricks)])
                self.assertIn("DATABRICKS_TOKEN_EXPIRES", sent)

    def test_claude_counts_a_year_from_when_this_token_was_first_seen(self):
        with mock.patch.dict(ct.os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": "secret-one"}):
            self.assertEqual(ct.claude(DAY, self.store), date(2027, 11, 26))  # the one in use since setup
        with mock.patch.dict(ct.os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": "secret-two"}):
            new = date(2028, 11, 19)
            self.assertEqual(ct.claude(date(2027, 11, 20), self.store), new)
            self.assertEqual(ct.claude(date(2027, 12, 1), self.store), new)
        self.assertNotIn(b"secret", self.store.get(ct.SEEN_KEY))


if __name__ == "__main__":
    unittest.main()

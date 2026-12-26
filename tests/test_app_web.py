"""lambdas/app_web.py: the app is served only at /<secret path>/<known file>; everything else is 404."""
import base64
import gzip
import json
import os
import re
import unittest
from unittest import mock

from appdata import export
from lambdas import app_web

SECRET = "0f3c2a9e-secret"


class RouteTest(unittest.TestCase):
    def test_known_files_under_the_secret_path(self):
        self.assertEqual(app_web.route(f"/{SECRET}/", SECRET), (200, "index.html"))
        self.assertEqual(app_web.route(f"/{SECRET}/data/desk.json", SECRET), (200, "data/desk.json"))
        self.assertEqual(app_web.route(f"/{SECRET}/data/stocks.json", SECRET), (200, "data/stocks.json"))
        self.assertEqual(app_web.route(f"/{SECRET}/data/live.json", SECRET), (200, "data/live.json"))

    def test_every_data_file_the_app_fetches_is_served(self):
        # A file missing from FILES reaches the phone as "not found" (stories.json was missed this way on 3 Dec).
        page = open(os.path.join(os.path.dirname(__file__), "..", "app", "index.html")).read()
        wanted = set(re.findall(r'fetch\("(data/[a-z]+\.json)"', page))
        self.assertIn("data/stories.json", wanted)
        for name in wanted:
            self.assertEqual(app_web.route(f"/{SECRET}/{name}", SECRET), (200, name), name)

    def test_the_lists_loaded_on_their_own_pages_are_exported_and_served(self):
        page = open(os.path.join(os.path.dirname(__file__), "..", "app", "index.html")).read()
        later = json.loads(re.search(r"const LATER = (\[.*?\]);", page)[1])
        self.assertEqual(tuple(later), export.LATER)
        for name in later:
            self.assertEqual(app_web.route(f"/{SECRET}/data/{name}.json", SECRET)[0], 200, name)

    def test_the_data_download_gives_up_and_falls_back_to_the_saved_copy(self):
        # 21 Dec: a stalled download kept the opening screen up for good; a time limit makes it an error,
        # and an error opens the copy saved on the phone.
        page = open(os.path.join(os.path.dirname(__file__), "..", "app", "index.html")).read()
        # Only with a saved copy to fall back on: with none, a slow line must still finish (21 Dec, 23:30: 0.5 MB took
        # 53 seconds and a phone with no saved copy showed "Couldn't load the data").
        self.assertIn('signal: localStorage.getItem("upx-desk") ? AbortSignal.timeout(20000) : undefined', page)
        self.assertIn('S.data = JSON.parse(localStorage.getItem("upx-desk"))', page)

    def test_the_bare_secret_redirects_to_the_folder(self):
        self.assertEqual(app_web.route(f"/{SECRET}", SECRET), (302, f"/{SECRET}/"))

    def test_anything_else_is_not_found(self):
        for path in ("/", "/index.html", f"/{SECRET}x/", f"/{SECRET}/../state/x", f"/{SECRET}/data/other.json", "/a/data/desk.json"):
            self.assertEqual(app_web.route(path, SECRET)[0], 404, path)

    def test_no_secret_configured_serves_nothing(self):
        self.assertEqual(app_web.route("//", "")[0], 404)


class HandlerTest(unittest.TestCase):
    def call(self, path, method="GET", body=b"<html>", missing=False, headers=None):
        s3 = mock.Mock()
        s3.exceptions.NoSuchKey = KeyError
        s3.get_object.side_effect = KeyError if missing else None
        s3.get_object.return_value = {"Body": mock.Mock(read=lambda: body)}
        env = {"APP_BUCKET": "upx-app-1", "APP_PATH": SECRET}
        with mock.patch.object(app_web, "_s3", s3), mock.patch.dict(os.environ, env):
            out = app_web.handler({"rawPath": path, "headers": headers or {},
                                       "requestContext": {"http": {"method": method}}}, None)
        return out, s3

    def test_serves_the_file_with_its_type_and_safety_headers(self):
        out, s3 = self.call(f"/{SECRET}/")
        self.assertEqual(out["statusCode"], 200)
        self.assertEqual(base64.b64decode(out["body"]), b"<html>")
        self.assertEqual(out["headers"]["content-type"], "text/html; charset=utf-8")
        self.assertEqual(out["headers"]["x-frame-options"], "DENY")
        s3.get_object.assert_called_once_with(Bucket="upx-app-1", Key="app/index.html")

    def test_data_is_never_cached_long(self):
        out, _ = self.call(f"/{SECRET}/data/desk.json", body=b"{}")
        self.assertEqual(out["headers"]["cache-control"], "no-cache")

    def test_data_is_sent_compressed_when_the_phone_accepts_gzip(self):
        # 21 Dec: desk.json was 4.3 MB sent as is; downloads stalled and it came near AWS's 6 MB response limit.
        body = b'{"rows": [' + b'{"a": 1}, ' * 5000 + b'{}]}'
        out, _ = self.call(f"/{SECRET}/data/desk.json", body=body, headers={"accept-encoding": "gzip, deflate, br"})
        self.assertEqual(out["headers"]["content-encoding"], "gzip")
        self.assertEqual(out["headers"]["vary"], "accept-encoding")
        zipped = base64.b64decode(out["body"])
        self.assertLess(len(zipped), len(body) // 10)
        self.assertEqual(gzip.decompress(zipped), body)

    def test_sent_as_is_when_gzip_is_not_accepted(self):
        out, _ = self.call(f"/{SECRET}/data/desk.json", body=b"{}")
        self.assertNotIn("content-encoding", out["headers"])
        self.assertEqual(base64.b64decode(out["body"]), b"{}")

    def test_only_get_and_head(self):
        self.assertEqual(self.call(f"/{SECRET}/", method="POST")[0]["statusCode"], 405)

    def test_a_missing_file_is_404(self):
        self.assertEqual(self.call(f"/{SECRET}/data/desk.json", missing=True)[0]["statusCode"], 404)


if __name__ == "__main__":
    unittest.main()

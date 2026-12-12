"""One-off: the fresh start before go-live (owner's Plan B, 1 Dec; run 6 Dec), and the real-pools-only reset before
the new intraday rules (owner, 12 Dec). Remove at the next review.

Usage: python scripts/fresh_start.py DAY [--real-only]          list what it would do, change nothing
       python scripts/fresh_start.py DAY [--real-only] --yes    do it
--real-only resets only the real pools (journal/, transcripts/, state/, claims/; the journal and pools landing files;
the forecasts; a full refresh of upx-trading) and keeps every shadow file, the lakehouse manifest and upx-shadows.
1. State bucket: every key under journal/, transcripts/, state/, shadows/, claims/, rehearsal/ and the lakehouse
   manifest is copied to archive/<DAY>/<key>, read back and compared, then deleted. Each pool and shadow starts
   again from its starting capital on its next run. Kept: feed/, nse/, history/, universe/, baseline/.
2. Lakehouse landing volume: the journal, pools and shadow files are deleted (the feed and NSE files stay).
3. upx.gold.forecasts is emptied.
4. upx-trading and upx-shadows are fully refreshed, so their tables hold only what is left (the feed).
Needs UPX_STATE_BUCKET, DATABRICKS_HOST and DATABRICKS_TOKEN.
"""
import json
import os
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from appdata import forecast, sql  # noqa: E402
from core import http, storage  # noqa: E402
from lakehouse import sync  # noqa: E402

ARCHIVE = ("journal/", "transcripts/", "state/", "shadows/", "claims/", "rehearsal/", "lakehouse/manifest.json")
LANDING = ("journal", "pools", "shadow_trades", "shadow_status", "shadow_ledgers")
REFRESH = ("trading", "shadows")
REAL_ARCHIVE, REAL_LANDING, REAL_REFRESH = ("journal/", "transcripts/", "state/", "claims/"), ("journal", "pools"), ("trading",)


def to_archive(store, real_only=False):
    return sorted({k for p in (REAL_ARCHIVE if real_only else ARCHIVE) for k in store.list(p)})


def archive(store, day, keys):
    """Copy each key under archive/<day>/, check the copy, then delete the original. Stops at the first bad copy."""
    for k in keys:
        body = store.get(k)
        store.put(f"archive/{day}/{k}", body)
        if store.get(f"archive/{day}/{k}") != body:
            raise RuntimeError(f"the archive copy of {k} does not match; nothing more deleted")
        store.delete(k)
    return len(keys)


def landing(folders=LANDING):
    """Every file in the landing folders to clear (Databricks Files API, page by page)."""
    files = []
    for folder in folders:
        token = ""
        while True:
            query = "?" + urllib.parse.urlencode({"page_token": token}) if token else ""
            reply = json.loads(http.request("GET", f"{sync._host()}/api/2.0/fs/directories{sync.VOLUME}/{folder}{query}",
                                            headers=sync._auth(), log_url=f"databricks list {folder}") or b"{}")
            files += [c["path"] for c in reply.get("contents") or [] if not c.get("is_directory")]
            token = reply.get("next_page_token")
            if not token:
                break
    return files


def clear_landing(files):
    for path in files:
        http.request("DELETE", f"{sync._host()}/api/2.0/fs/files{urllib.parse.quote(path)}", headers=sync._auth(),
                     log_url=f"databricks delete {path}")


if __name__ == "__main__":
    day, yes, real = sys.argv[1], "--yes" in sys.argv, "--real-only" in sys.argv
    folders, refresh = (REAL_LANDING, REAL_REFRESH) if real else (LANDING, REFRESH)
    store = storage.S3(os.environ["UPX_STATE_BUCKET"])
    keys, files = to_archive(store, real), landing(folders)
    by = {}
    for k in keys:
        by[k.split("/", 1)[0]] = by.get(k.split("/", 1)[0], 0) + 1
    print(f"state bucket: {len(keys)} keys to archive under archive/{day}/ ({', '.join(f'{p} {n}' for p, n in sorted(by.items()))})")
    print(f"landing volume: {len(files)} files to delete ({', '.join(folders)})")
    print(f"forecasts: {sql.query(f'SELECT count(*) AS n FROM {forecast.TABLE}')[0]['n']} rows to delete")
    if not yes:
        print("nothing changed (list only); run again with --yes")
        sys.exit(0)
    print(f"archived {archive(store, day, keys)} keys")
    clear_landing(files)
    print(f"deleted {len(files)} landing files")
    sql.query(f"DELETE FROM {forecast.TABLE}")
    print("forecasts emptied")
    failed = []
    for p in refresh:
        state, errors = sync.wait(*sync.start_pipeline(p, full_refresh=True))
        print(f"upx-{p} full refresh: {state}" + (f" {errors}" if errors else ""))
        if state != "COMPLETED":
            failed.append(p)
    sys.exit(f"full refresh failed: {failed}" if failed else 0)

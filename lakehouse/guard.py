"""Stop calling Databricks for the rest of the day when it keeps failing the same way (owner, 14 Dec).

On 14 Dec the Free Edition's daily compute ran out: every later start failed with the same RESOURCE_EXHAUSTED
message, and each one used more of the next day's patience (and Databricks retried each update five times).
  - a quota message stops the day's Databricks work at once (it only clears the next day);
  - any other message pauses it for an hour when the same one comes twice in a row: that skips the rest of the
    load that failed, and the next load (they are at least 70 minutes apart) tries again (owner, 21 Dec: one
    warehouse hiccup at 08:50 had kept every load off Databricks all day);
  - a success, or a new day, clears it.
While stopped, the lakehouse job still copies files to the landing volume, but starts no pipeline and runs no
SQL (app data, forecasts, the pools' inputs); the app keeps its last good data. One Telegram ⚠️ when it stops.
"""
import re
from datetime import datetime, timedelta, timezone

from core import storage

KEY = "lakehouse/guard.json"  # in the state bucket
QUOTA = ("RESOURCE_EXHAUSTED", "free daily limit", "exceeded resource limits")
PAUSE = timedelta(minutes=60)  # shorter than the shortest gap between loads (20:05 to 21:15)


def _plain(message):
    """The message without update and statement ids, so two failures of the same kind compare equal."""
    return re.sub(r"\b[0-9a-f]{6,}(?:-[0-9a-f]{4,})*\b", "…", str(message))[:300]


def _now(now):
    return now or datetime.now(timezone.utc)


def _current(store, day, now):
    """Today's guard record, or a fresh one when it is from another day or its pause has ended."""
    g = storage.get_json(KEY, store=store) or {}
    if g.get("day") != str(day) or (g.get("until") and _now(now) >= datetime.fromisoformat(g["until"])):
        return {"day": str(day)}
    return g


def stopped(store, day, now=None):
    """The message that stopped Databricks work (for today, or for the hour), or None."""
    g = _current(store, day, now)
    return g.get("message") if g.get("stopped") else None


def failed(store, day, message, tg=None, now=None):
    """Note a Databricks failure. Returns True when Databricks work is now stopped."""
    g = _current(store, day, now)
    if g.get("stopped"):
        return True
    msg = _plain(message)
    quota = any(q.lower() in msg.lower() for q in QUOTA)
    stop = quota or g.get("last") == msg
    g.update(last=msg, stopped=stop, message=msg if stop else None)
    if stop and not quota:
        g["until"] = (_now(now) + PAUSE).isoformat()
    storage.put_json(KEY, g, store=store)
    if stop and tg:
        why = ("stopped for today: the free daily compute ran out" if quota
               else "paused for an hour: the same failure twice")
        try:
            tg.send(f"⚠️ Databricks {why}.\n{msg[:200]}\nFiles are still copied; the app keeps its last data. "
                    f"It tries again {'tomorrow' if quota else 'at the next load'}.")
        except Exception as err:  # noqa: BLE001 - the guard itself is saved either way
            print(f"telegram failed: {err}")
    return stop


def ok(store):
    """A Databricks run worked: clear any failure."""
    if storage.get_json(KEY, store=store):
        storage.put_json(KEY, {}, store=store)

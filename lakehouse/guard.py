"""Stop calling Databricks for the rest of the day when it keeps failing the same way (owner, 14 Dec).

On 14 Dec the Free Edition's daily compute ran out: every later start failed with the same RESOURCE_EXHAUSTED
message, and each one used more of the next day's patience (and Databricks retried each update five times).
  - a quota message stops the day's Databricks work at once (it only clears the next day);
  - any other message stops it when the same one comes twice in a row that day;
  - a success, or a new day, clears it.
While stopped, the lakehouse job still copies files to the landing volume, but starts no pipeline and runs no
SQL (app data, forecasts, the pools' inputs); the app keeps its last good data. One Telegram ⚠️ when it stops.
"""
import re

from core import storage

KEY = "lakehouse/guard.json"  # in the state bucket
QUOTA = ("RESOURCE_EXHAUSTED", "free daily limit", "exceeded resource limits")


def _plain(message):
    """The message without update and statement ids, so two failures of the same kind compare equal."""
    return re.sub(r"\b[0-9a-f]{6,}(?:-[0-9a-f]{4,})*\b", "…", str(message))[:300]


def stopped(store, day):
    """The message that stopped today's Databricks work, or None."""
    g = storage.get_json(KEY, store=store) or {}
    return g.get("message") if g.get("day") == str(day) and g.get("stopped") else None


def failed(store, day, message, tg=None):
    """Note a Databricks failure. Returns True when today's Databricks work is now stopped."""
    g = storage.get_json(KEY, store=store) or {}
    msg = _plain(message)
    if g.get("day") != str(day):
        g = {"day": str(day)}
    if g.get("stopped"):
        return True
    quota = any(q.lower() in msg.lower() for q in QUOTA)
    stop = quota or g.get("last") == msg
    g.update(last=msg, stopped=stop, message=msg if stop else None)
    storage.put_json(KEY, g, store=store)
    if stop and tg:
        try:
            tg.send(f"⚠️ Databricks stopped for today: {'the free daily compute ran out' if quota else 'the same failure twice'}.\n"
                    f"{msg[:200]}\nFiles are still copied; the app keeps its last data. It tries again tomorrow.")
        except Exception as err:  # noqa: BLE001 - the guard itself is saved either way
            print(f"telegram failed: {err}")
    return stop


def ok(store):
    """A Databricks run worked: clear any failure."""
    if storage.get_json(KEY, store=store):
        storage.put_json(KEY, {}, store=store)

"""Minute history for the backtests (B2): Upstox 1-minute candles from January 2022 for today's Nifty 500, the
Nifty 50 and the sector indices, plus each one's daily candles from 2020. Kept in the state bucket:

  history/minutes/<year>/<SYMBOL>.json.gz     one file per stock (or "_<index name>") and year
  history/daily/<SYMBOL>.json.gz              daily candles from 2020 (for the 200-day and 20-day context)

Each file: {"through": "YYYY-MM", "days": {"YYYY-MM-DD": [["HH:MM", open, high, low, close, volume], ...]}}.
Resumable: a finished year is never fetched again; the current year is fetched again once another month has ended.
Runs at night (.github/workflows/backfill.yml, started 22:00 and 03:30 IST) and stops by 06:00, and after 5.5 hours
at most (GitHub's 6-hour job limit), so it never meets the trading day;
the Upstox client keeps every call inside the rate limits (about 1,600 calls in 30 minutes).
Today's members only (shortcut: stocks that left the Nifty 500 since 2022 are missing, so results lean
optimistic; the backtest report says so. Upgrade with old index lists if the results are used for a decision).

  python -m backtest.backfill        (needs UPX_STATE_BUCKET and the Upstox token in SSM)
"""
import gzip
import json
import os
from datetime import date, datetime, timedelta, timezone

from core import storage, upstox
from trader import universe

IST = timezone(timedelta(hours=5, minutes=30))
FIRST_YEAR = 2022
DAILY_FROM = date(2020, 1, 1)
STOP_AT = (6, 0)  # IST, the next morning
LONGEST = timedelta(hours=5, minutes=30)


def pack(rows, through):
    days = {}
    for r in rows:
        days.setdefault(r["ts"][:10], []).append([r["ts"][11:16], r["open"], r["high"], r["low"], r["close"],
                                                   r.get("volume") or 0])
    return gzip.compress(json.dumps({"through": through, "days": days}, separators=(",", ":")).encode())


def unpack(body):
    return json.loads(gzip.decompress(body))


def last_full_month(today):
    return (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def year_span(year, today):
    end = min(date(year, 12, 31), today.replace(day=1) - timedelta(days=1))
    return date(year, 1, 1), end


def due(store, key, through):
    """True if the file is missing or ends before `through` (a month that has finished since)."""
    body = store.get(key)
    return body is None or unpack(body)["through"] < through


def jobs(today, stocks, indices):
    """(state key, Upstox key, unit, start, end, through) for every file, oldest year first, so each night
    finishes whole years."""
    names = dict(stocks, **{f"_{n}": k for n, k in indices.items()})
    out = [(f"history/daily/{n}.json.gz", k, "days", DAILY_FROM, today - timedelta(days=1), last_full_month(today))
           for n, k in sorted(names.items())]
    for year in range(FIRST_YEAR, today.year + 1):
        start, end = year_span(year, today)
        if start > end:
            continue
        through = min(f"{year}-12", last_full_month(today))
        out += [(f"history/minutes/{year}/{n}.json.gz", k, "minutes", start, end, through) for n, k in sorted(names.items())]
    return out


def night_stop(now):
    """When a run started at `now` must stop: 06:00 IST or 5.5 hours, whichever comes first. None between 06:00
    and 22:00: no run in the trading day (a run queued behind a long one may start late)."""
    if STOP_AT[0] <= now.hour < 22:
        return None
    morning = (now + timedelta(days=1 if now.hour >= 22 else 0)).replace(hour=STOP_AT[0], minute=STOP_AT[1],
                                                                       second=0, microsecond=0)
    return min(morning, now + LONGEST)


def run(today, store, ux, stocks, indices, now=None, stop_at=None):
    """Fetch every file still due, until stop_at. Returns {fetched, left, failed}."""
    now = now or (lambda: datetime.now(IST).replace(tzinfo=None))
    todo = [j for j in jobs(today, stocks, indices) if due(store, j[0], j[5])]
    fetched, failed = 0, []
    for n, (key, ukey, unit, start, end, through) in enumerate(todo):
        if now() >= stop_at:
            return {"fetched": fetched, "left": len(todo) - n, "failed": failed}
        try:
            rows = ux.historical_candles(ukey, unit, 1, start, end)
        except (RuntimeError, upstox.UpstoxError) as err:  # one stock's gap must not stop the night
            failed.append(f"{key}: {str(err)[:120]}")
            continue
        store.put(key, pack(rows, through))
        fetched += 1
    return {"fetched": fetched, "left": 0, "failed": failed}


if __name__ == "__main__":
    now = datetime.now(IST).replace(tzinfo=None)
    stop = night_stop(now)
    if stop is None:
        raise SystemExit(f"{now:%H:%M} IST is outside the night window (22:00-06:00); not running")
    store = storage.S3(os.environ["UPX_STATE_BUCKET"])
    ins = upstox.instruments()
    members = universe.nifty500(store=store)
    stocks = {s: ins["eq"][s]["key"] for s in members if s in ins["eq"]}
    names = {"Nifty 50", "India VIX", universe.FALLBACK_INDEX, *universe.SECTOR_INDEX.values()}
    indices = {n: ins["index"][n] for n in sorted(names) if n in ins["index"]}
    out = run(now.date(), store, upstox, stocks, indices, stop_at=stop)
    print(json.dumps({**out, "stocks": len(stocks), "indices": len(indices), "failed": out["failed"][:20]}))

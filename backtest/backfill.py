"""Minute history for the backtests (B2): Upstox 1-minute candles from January 2022 for today's Nifty 500, the
Nifty 50 and the sector indices, plus each one's daily candles from 2020. Kept in the state bucket:

  history/minutes/<year>/<SYMBOL>.json.gz     one file per stock (or "_<index name>") and year
  history/daily/<SYMBOL>.json.gz              daily candles from 2020 (for the 200-day and 20-day context)

Each file: {"through": "YYYY-MM", "days": {"YYYY-MM-DD": [["HH:MM", open, high, low, close, volume], ...]}}.
Resumable: a finished year is never fetched again; the current year is fetched again once another month has ended.
What each file holds is kept in history/index.json, so the check reads that one small file (from 18 Dec).
Runs only outside the trading day and the other Upstox jobs (WINDOWS below, owner 2 Dec). Started by hand only,
before a backtest (.github/workflows/backfill.yml; owner, 18 Dec: no schedule); a run inside a window works until the window closes or
5.5 hours have passed (GitHub's 6-hour job limit), and a run outside one ends at once;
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
LONGEST = timedelta(hours=5, minutes=30)
# When it may run, India time, by weekday (Mon=0): clear of the brief (08:40), app update (08:50), sessions
# (08:58-15:20), live job, pools (20:45), shadows (16:10), lakehouse and forecasts (20:05), and on Saturday the
# app update (08:50) and the long-term pool (10:15).
WEEKDAY = (("00:00", "08:30"), ("18:30", "19:55"), ("20:30", "24:00"))
WINDOWS = {0: WEEKDAY, 1: WEEKDAY, 2: WEEKDAY, 3: WEEKDAY, 4: WEEKDAY,
           5: (("00:00", "08:30"), ("11:00", "24:00")), 6: (("00:00", "24:00"),)}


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


INDEX = "history/index.json"  # {file: its last full month}, so a check reads one small file, not 2.2 GB


def load_index(store, todo):
    """The index; without one (before 18 Dec), each file is read once to build it. Reading every file to check it,
    every hour, downloaded 246 GB from S3 on 2-10 Dec ($16.63 of data sent out of AWS)."""
    index = storage.get_json(INDEX, store=store)
    if index is not None:
        return index
    index = {}
    for job in todo:
        body = store.get(job[0])
        if body is not None:
            index[job[0]] = unpack(body)["through"]
    storage.put_json(INDEX, index, store=store)
    return index


def due(index, key, through):
    """True if the file is missing or ends before `through` (a month that has finished since)."""
    return index.get(key, "") < through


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


def _t(day, hm):
    return datetime.combine(day, datetime.min.time()) + timedelta(hours=int(hm[:2]), minutes=int(hm[3:]))


def window_end(now):
    """The end of the window `now` is in, or None. A window ending at 24:00 runs on into a next-day window that
    starts at 00:00 (one day ahead at most; the 5.5-hour cap stops a run long before that matters)."""
    hm = now.strftime("%H:%M")
    for start, end in WINDOWS[now.weekday()]:
        if start <= hm < end:
            if end != "24:00":
                return _t(now.date(), end)
            nxt = now.date() + timedelta(days=1)
            start2, end2 = WINDOWS[nxt.weekday()][0]
            return _t(nxt, end2) if start2 == "00:00" else _t(nxt, "00:00")
    return None


def stop_for(now):
    """When a run started at `now` must stop: its window's end or 5.5 hours, whichever comes first; None outside."""
    end = window_end(now)
    return min(end, now + LONGEST) if end else None


def run(today, store, ux, stocks, indices, now=None, stop_at=None):
    """Fetch every file still due, until stop_at. Returns {fetched, left, failed}."""
    now = now or (lambda: datetime.now(IST).replace(tzinfo=None))
    every = jobs(today, stocks, indices)
    index = load_index(store, every)
    todo = [j for j in every if due(index, j[0], j[5])]
    fetched, failed = 0, []
    try:
        for n, (key, ukey, unit, start, end, through) in enumerate(todo):
            if now() >= stop_at:
                return {"fetched": fetched, "left": len(todo) - n, "failed": failed}
            try:
                rows = ux.historical_candles(ukey, unit, 1, start, end)
            except (RuntimeError, upstox.UpstoxError) as err:  # one stock's gap must not stop the night
                failed.append(f"{key}: {str(err)[:120]}")
                continue
            store.put(key, pack(rows, through))
            index[key] = through
            fetched += 1
            if fetched % 50 == 0:  # a run stopped by GitHub keeps most of its progress
                storage.put_json(INDEX, index, store=store)
        return {"fetched": fetched, "left": 0, "failed": failed}
    finally:
        if fetched:
            storage.put_json(INDEX, index, store=store)


if __name__ == "__main__":
    now = datetime.now(IST).replace(tzinfo=None)
    stop = stop_for(now)
    if stop is None:
        print(f"{now:%a %H:%M} IST is outside the backfill windows; not running")
        raise SystemExit(0)
    store = storage.S3(os.environ["UPX_STATE_BUCKET"])
    ins = upstox.instruments()
    members = universe.nifty500(store=store)
    stocks = {s: ins["eq"][s]["key"] for s in members if s in ins["eq"]}
    names = {"Nifty 50", "India VIX", universe.FALLBACK_INDEX, *universe.SECTOR_INDEX.values()}
    indices = {n: ins["index"][n] for n in sorted(names) if n in ins["index"]}
    out = run(now.date(), store, upstox, stocks, indices, stop_at=stop)
    print(json.dumps({**out, "stocks": len(stocks), "indices": len(indices), "failed": out["failed"][:20]}))

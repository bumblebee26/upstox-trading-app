"""The app's live file during market hours. Never wakes Databricks (owner, 14 Dec: the free daily compute ran out).

Started by the AWS kicker every 10 minutes, 09:05-15:55 IST on weekdays; does nothing outside 09:15-15:35.
  python -m appdata.live   (needs UPX_STATE_BUCKET, UPX_APP_BUCKET)

Each run, from Upstox and the state bucket only:
  app/data/live.json   Nifty 50, Sensex and India VIX now; the intraday pool's balance, open positions at their
                       live price and watchlist; today's intraday events from the journal; today's Telegram messages
                       (feed/<day>/, each file read once), so the app is at most 10 minutes behind Telegram (the
                       20:05 lakehouse load keeps them for history).
The phone reads it every 60 seconds while the app is open in market hours. Forecasts of the trades taken are made
once a day at 20:05 (appdata/forecast.py); until 14 Dec this job also made them live.
"""

import json
import os
from datetime import datetime, time, timedelta, timezone

from appdata import markets
from core import storage, upstox

IST = timezone(timedelta(hours=5, minutes=30))
# Until 15:55: from 7 Dec 2026 the NSE closing auction (F&O stocks) runs 15:30-15:40, with closing prices by 15:45.
OPEN, CLOSE = time(9, 15), time(15, 55)
LIVE = "app/data/live.json"
SHOWN = {"review", "fill", "exit", "skipped", "not_approved", "pass", "missed", "expired"}


def in_market(now):
    return now.weekday() < 5 and OPEN <= now.time() <= CLOSE


def feed_today(store, day, previous=None):
    """Today's Telegram messages from feed/<day>/ as the app's feed rows, newest first. sent_at is the time saved
    when Telegram accepted the message (India time, with its +05:30). Rows already in `previous` aren't read again."""
    have = {r.get("key"): r for r in previous or [] if r.get("key")}
    rows = []
    for key in store.list(f"feed/{day}/"):
        if key not in have:
            m = storage.get_json(key, store=store) or {}
            have[key] = {"key": key, "sent_at": m.get("ts"), "message_id": m.get("id"), "text": m.get("text"),
                         "reply_to": m.get("reply_to")}
        rows.append(have[key])
    return sorted(rows, key=lambda r: r["sent_at"] or "", reverse=True)


def build(now, events, state, prices, previous, feed=None):
    """The live file. prices: {index item or symbol: last price}."""
    day = now.date().isoformat()
    prev = previous if previous and previous.get("day") == day else {}
    held = [{"symbol": s, "qty": p.get("qty"), "avg": p.get("fill_price"), "now": prices.get(s), "side": p.get("side"),
             "stop": p.get("stop"), "target": p.get("target"), "since": (p.get("opened_at") or "")[:10],
             "setup": p.get("setup"), "exit_rule": p.get("exit_rule")}
            for s, p in sorted((state.get("positions") or {}).items())]
    shown = [{"trade_date": day, "pool": "intraday", "event": e["event"], "at_ist": e.get("at") or e.get("written_at"),
              "written_at": e.get("written_at"), "symbol": e.get("symbol"), "side": e.get("side"), "qty": e.get("qty"),
              "price": e.get("price"), "net_rs": e.get("net_rs"), "reason": e.get("reason"), "review_id": e.get("review_id"),
              "entry": e.get("entry"), "stop": e.get("stop"), "target": e.get("target"),
              "decided_at": e.get("decided_at"), "decided_price": e.get("decided_price"), "fill_basis": e.get("fill_basis"),
              "setup": e.get("setup"), "veto": e.get("veto"), "why": e.get("why")}
             for e in events if e.get("event") in SHOWN]
    return {"day": day, "updated_at": now.isoformat(timespec="seconds"), "rehearsal": storage.showing_rehearsal(),
            "indices": {k: prices[k] for k in markets.INDICES if prices.get(k) is not None},
            "intraday": {"balance": state.get("balance"), "day_start": state.get("day_start_balance"), "positions": held,
                         "watchlist": [dict(w, symbol=s) for s, w in (state.get("watchlist") or {}).items()]}, "events": shown,
            "feed": prev.get("feed") or [] if feed is None else feed}


def _journal(store, day):
    """Today's intraday journal, each event once (its newest copy), in order."""
    body = store.get(f"journal/{day}.jsonl")
    latest = {}
    for line in (body or b"").decode("utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        latest.pop(e.get("event_id"), None)
        latest[e.get("event_id")] = e
    return list(latest.values())


def run(now, state_store, app_store, ux=upstox):
    if not in_market(now):
        return {"skipped": f"{now:%a %H:%M} is outside market hours"}
    day = now.date()
    trading = storage.trading(state_store)  # the rehearsal's ledger and journal while one is shown
    events = _journal(trading, day)
    state = storage.get_json("state/intraday.json", store=trading) or {}
    previous = storage.get_json(LIVE, store=app_store)
    need = set(state.get("positions") or {})
    keys = upstox.instruments()["eq"] if need else {}
    asked = dict(markets.INDICES, **{s: keys[s]["key"] for s in need if s in keys})
    try:
        q = ux.quotes(list(asked.values()))
    except Exception as err:  # noqa: BLE001 - keep going with the last prices the app has
        print(f"quotes failed: {err}")
        q = {}
    prices = {name: q[key]["last_price"] for name, key in asked.items() if key in q}
    failed = []
    try:  # Telegram messages come from the real store (a rehearsal sends none)
        feed = feed_today(state_store, day.isoformat(), ((previous or {}).get("feed") if (previous or {}).get("day") == day.isoformat() else None))
    except Exception as err:  # noqa: BLE001 - the prices still go out; the app keeps the last feed
        print(f"feed failed: {err}")
        failed.append("feed")
        feed = None
    out = build(now, events, state, prices, previous, feed)
    storage.put_json(LIVE, out, store=app_store)
    return {"prices": len(prices), "events": len(out["events"]), "failed": failed}


if __name__ == "__main__":
    print(json.dumps(run(datetime.now(IST), storage.S3(os.environ["UPX_STATE_BUCKET"]),
                         storage.S3(os.environ["UPX_APP_BUCKET"]))))

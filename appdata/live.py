"""The app's live file and live intraday forecasts, during market hours.

Started by the AWS kicker every 10 minutes, 09:05-15:55 IST on weekdays; does nothing outside 09:15-15:35.
  python -m appdata.live   (needs UPX_STATE_BUCKET, UPX_APP_BUCKET, DATABRICKS_HOST, DATABRICKS_TOKEN)

Each run, without waking Databricks:
  app/data/live.json   Nifty 50, Sensex and India VIX now; the intraday pool's balance and open positions at
                       their live price; today's intraday events from the journal; today's live forecasts; today's
                       Telegram messages (feed/<day>/, each file read once), so the app is at most 10 minutes
                       behind Telegram (the 20:05 lakehouse load keeps them for history).
The phone reads it every 60 seconds while the app is open in market hours.

Only when an intraday proposal has been decided (filled, skipped, not approved, missed or expired; never before
the owner's YES/NO), its forecast is made (appdata/forecast.py, the same model and inputs as the 20:05 run),
saved, sent to Telegram as one line and added to the live file. The 20:05 run then fills in the actual prices.
Forecasts are for comparison only: the trading code never reads them.
"""

import json
import os
from datetime import datetime, time, timedelta, timezone

from appdata import forecast, markets, sql
from core import storage, upstox
from trader import messages, telegram

IST = timezone(timedelta(hours=5, minutes=30))
# Until 15:55: from 7 Dec 2026 the NSE closing auction (F&O stocks) runs 15:30-15:40, with closing prices by 15:45.
OPEN, CLOSE = time(9, 15), time(15, 55)
LIVE = "app/data/live.json"
DECIDED = {"fill", "skipped", "not_approved", "missed", "expired"}
SHOWN = {"review", "fill", "exit", "skipped", "not_approved", "pass", "missed", "expired"}


def in_market(now):
    return now.weekday() < 5 and OPEN <= now.time() <= CLOSE


def ready(events, done):
    """Reviews whose trade has been decided and that have no forecast yet."""
    decided = {e.get("review_id") for e in events if e.get("event") in DECIDED}
    return [e for e in events if e.get("event") == "review" and e.get("review_id") in decided and e["review_id"] not in done]


def items(reviews):
    return [{"pool": "intraday", "source": "ai", "ref": r["review_id"], "symbol": r["symbol"], "side": r.get("side"),
             "stop": r.get("stop"), "target": r.get("target"), "start_at": r["at"], "start_price": r["entry"]}
            for r in reviews if r.get("entry") and r.get("at")]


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


def build(now, events, state, prices, previous, new_rows, feed=None):
    """The live file. prices: {index item or symbol: last price}. A new day drops yesterday's forecasts."""
    day = now.date().isoformat()
    prev = previous if previous and previous.get("day") == day else {}
    forecasts = (prev.get("forecasts") or []) + new_rows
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
                         "watchlist": [dict(w, symbol=s) for s, w in (state.get("watchlist") or {}).items()]}, "events": shown, "forecasts": forecasts,
            "feed": prev.get("feed") or [] if feed is None else feed,
            "done": sorted(set(prev.get("done") or []) | {r["ref"] for r in new_rows})}


def message(rows):
    """One Telegram line from a forecast's rows: its last step (the 15:15 exit) and band."""
    end = max(rows, key=lambda r: r["step"])
    return (f"Forecast for {end['symbol']} (comparison only): {messages.inr(end['forecast'])} by {end['x'][11:16]}, "
            f"band {messages.inr(end['lower'])}–{messages.inr(end['upper'])}")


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


def run(now, state_store, app_store, query=sql.query, ux=upstox, tg=telegram):
    if not in_market(now):
        return {"skipped": f"{now:%a %H:%M} is outside market hours"}
    day = now.date()
    trading = storage.trading(state_store)  # the rehearsal's ledger and journal until go-live
    events = _journal(trading, day)
    state = storage.get_json("state/intraday.json", store=trading) or {}
    previous = storage.get_json(LIVE, store=app_store)
    done = set((previous or {}).get("done") or []) if (previous or {}).get("day") == day.isoformat() else set()
    todo = items(ready(events, done))
    need = {s for s in state.get("positions") or {}} | {i["symbol"] for i in todo}
    keys = upstox.instruments()["eq"] if need else {}
    asked = dict(markets.INDICES, **{s: keys[s]["key"] for s in need if s in keys})
    try:
        q = ux.quotes(list(asked.values()))
    except Exception as err:  # noqa: BLE001 - keep going with the last prices the app has
        print(f"quotes failed: {err}")
        q = {}
    prices = {name: q[key]["last_price"] for name, key in asked.items() if key in q}

    new_rows, failed = [], []
    if todo:
        try:
            keep, observed, actuals = forecast._intraday(
                day, [i for i in todo if i["symbol"] in keys],
                lambda s: ux.historical_candles(keys[s]["key"], "minutes", 5, day - timedelta(days=10), day - timedelta(days=1))
                + ux.intraday_candles(keys[s]["key"], 5))
            if keep:
                query(forecast.CREATE)
                query(forecast.intraday_sql(day, keep, observed, actuals), max_wait=600)
                refs = ", ".join(forecast.lit(i["ref"]) for i in keep)
                new_rows = query(f"""SELECT pool, source, ref, symbol, side, stop, target, start_price, start_at, made_on,
                    true AS first, true AS latest, unit, step, target_at AS x, forecast, lower, upper, actual
                    FROM {forecast.TABLE} WHERE made_on = DATE'{day}' AND unit = '5m' AND source = 'ai' AND ref IN ({refs})
                    ORDER BY ref, step""")
                for ref in sorted({r["ref"] for r in new_rows}):
                    try:
                        tg.send(message([r for r in new_rows if r["ref"] == ref]))
                    except Exception as err:  # noqa: BLE001 - the forecast is saved either way
                        print(f"telegram failed for {ref}: {err}")
        except Exception as err:  # noqa: BLE001 - the live prices still go out; the 20:05 run makes it instead
            print(f"live forecasts failed: {err}")
            failed.append("forecasts")
    try:  # Telegram messages come from the real store (a rehearsal sends none)
        feed = feed_today(state_store, day.isoformat(), ((previous or {}).get("feed") if (previous or {}).get("day") == day.isoformat() else None))
    except Exception as err:  # noqa: BLE001 - the prices still go out; the app keeps the last feed
        print(f"feed failed: {err}")
        failed.append("feed")
        feed = None
    out = build(now, events, state, prices, previous, new_rows, feed)
    storage.put_json(LIVE, out, store=app_store)
    return {"prices": len(prices), "events": len(out["events"]), "new_forecasts": len({r["ref"] for r in new_rows}),
            "failed": failed}


if __name__ == "__main__":
    print(json.dumps(run(datetime.now(IST), storage.S3(os.environ["UPX_STATE_BUCKET"]),
                         storage.S3(os.environ["UPX_APP_BUCKET"]))))

"""The app's data, built as the last step of the Lakehouse job (after the pipelines), into the upx-app bucket:

  app/data/desk.json    the datasets (one per appdata/queries/*.sql file), the market values, the pools' holdings
                        and limits (from the trader's state bucket) and the last day's per-trade candle charts
  app/data/<name>.json  the three big lists (LATER), which the app loads when their page opens
  app/data/stocks.json  every NSE stock for search and Explore (rebuilt once a day), with the index lists
  history/markets/      the market values book (today and the previous saved day) and a copy for each day
  history/indices/      the index lists (refreshed once a month)
  brief/watchlist.json  in the state bucket: gold.watchlist's top 10 Nifty 500 stocks, for the 08:40 brief
  brief/pools.json      in the state bucket: the swing and long-term pools' inputs from the lakehouse (gold.watchlist,
                        the deals board, 10 days of filings, board meetings in the next 3 weeks), Nifty 500 only

A query that fails keeps its previous rows (and is listed in "failed"), so one late table never blanks the app.
Usage: python -m appdata.export   (needs UPX_APP_BUCKET, UPX_STATE_BUCKET, DATABRICKS_HOST, DATABRICKS_TOKEN)
"""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from appdata import live, markets, sql, state, stocks
from core import http, storage, upstox
from lakehouse import guard
from shadows import rules
from trader import telegram

IST = timezone(timedelta(hours=5, minutes=30))
QUERIES = Path(__file__).parent / "queries"
DESK, STOCKS = "app/data/desk.json", "app/data/stocks.json"
LATER = ("forecast_lines", "shadow_trades", "deals")  # big lists in files of their own, loaded when their page opens
WARN_BYTES = 4_000_000  # a phone can keep a saved copy of about 5 MB; past that it silently keeps an old one (26 Dec)
BOOK, INDICES = "history/markets/book.json", "history/indices/book.json"
WATCHLIST = "brief/watchlist.json"  # in the state bucket, read by the 08:40 brief (trader/brief.py)
POOL_INPUTS = "brief/pools.json"     # in the state bucket, read by the 20:45 pools job (trader/pools.py)
FILINGS_10D = """SELECT symbol, date_format(filed_at, "yyyy-MM-dd'T'HH:mm:ss'+05:30'") AS filed_at, what,
       left(detail, 300) AS detail
FROM upx.silver.filings WHERE filed_at >= current_timestamp() - INTERVAL 10 DAYS ORDER BY filed_at DESC"""
MEETINGS_3W = """SELECT symbol, CAST(day AS STRING) AS day, purpose FROM upx.silver.board_meetings
WHERE day BETWEEN current_date() AND date_add(current_date(), 21) ORDER BY day"""


def pool_inputs(day, datasets, n500, query):
    """The swing and long-term pools' lakehouse inputs (owner, 13 Dec): stocks picked on fundamentals and news."""
    keep = lambda rows: [r for r in rows if r.get("symbol") in n500]  # noqa: E731
    watch = keep((datasets.get("watchlist") or {}).get("rows", []))
    return {"exported_on": day.isoformat(), "data_day": watch[0]["day"] if watch else None, "watchlist": watch,
            "deals": keep((datasets.get("deals") or {}).get("rows", [])),
            "filings": keep(query(FILINGS_10D)), "meetings": keep(query(MEETINGS_3W))}


def run_queries(previous, query=sql.query, folder=QUERIES, store=None, day=None):
    """({dataset: {rows}}, [failed]) for every .sql file in folder. When Databricks is stopped for the day
    (lakehouse/guard.py), or a query failure stops it, the rest keep their last good rows without asking."""
    old = (previous or {}).get("datasets") or {}
    datasets, failed = {}, []
    stop = bool(store and guard.stopped(store, day))
    for f in sorted(Path(folder).glob("*.sql")):
        if not stop:
            try:
                datasets[f.stem] = {"rows": query(f.read_text())}
                continue
            except Exception as err:  # noqa: BLE001 - keep the last good rows for this one dataset
                print(f"dataset {f.stem} failed: {err}")
                stop = bool(store and guard.failed(store, day, err))
        failed.append(f.stem)
        if f.stem in old:
            datasets[f.stem] = old[f.stem]
    return datasets, failed


def stock_file(day, app, fetch):
    """Rebuild stocks.json once a day (the instrument file changes daily; index lists monthly)."""
    have = storage.get_json(STOCKS, store=app)
    if have and have.get("day") == day.isoformat():
        return have.get("failed", [])
    book = stocks.index_lists(storage.get_json(INDICES, store=app), day.strftime("%Y-%m"), fetch=fetch)
    storage.put_json(INDICES, book, store=app)
    gz = fetch("GET", upstox.INSTRUMENTS_URL, timeout=60)
    eq = upstox.parse_instruments(gz)["eq"]
    nse = book["lists"]
    lists = dict(list(nse.items())[:1] + [("Sensex", stocks.sensex(nse))] + list(nse.items())[1:])  # chip order: Nifty 50, Sensex, ...
    storage.put_json(STOCKS, {"day": day.isoformat(), "stocks": stocks.stock_list(eq, lists, stocks.fo_lots(gz, set(eq))),
                              "indices": {k: [r["symbol"] for r in v] for k, v in lists.items()},
                              "failed": book["failed"]}, store=app)
    return book["failed"]


def build(day, app, query=sql.query, fetch=http.request, market_values=markets.fetch_all, trader=None,
          candles=state.upstox_candles, world=markets.world, home=markets.close_to_home, holidays=upstox.holidays):
    previous = storage.get_json(DESK, store=app)
    gstore = trader or storage.backend()  # the guard lives in the state bucket
    datasets, failed = run_queries(previous, query=query, store=gstore, day=day.isoformat())
    closes = {r["symbol"]: r.get("close") for r in (datasets.get("eq_day") or {}).get("rows", []) if "symbol" in r}
    try:  # the pools' holdings and limits, read from the trader's state bucket (read-only here)
        pools = state.pools(storage.trading(trader or storage.backend()), closes)
    except Exception as err:  # noqa: BLE001 - keep the last good copy
        print(f"pools failed: {err}")
        failed.append("pools")
        pools = (previous or {}).get("pools") or {}
    charts = state.trade_charts((datasets.get("decisions") or {}).get("rows", []), candles)
    vals, missing = market_values()
    book = markets.update(storage.get_json(BOOK, store=app), vals)
    storage.put_json(BOOK, book, store=app)
    storage.put_json(f"history/markets/{day.isoformat()}.json", vals, store=app)
    try:
        index_failed = stock_file(day, app, fetch)
    except Exception as err:  # noqa: BLE001 - the stock list keeps yesterday's file
        print(f"stock list failed: {err}")
        index_failed = ["stock list"]
    try:  # the brief's watchlist, for 08:40: Nifty 500 members only (drops ETFs and small names), top 10
        n500 = set(((storage.get_json(STOCKS, store=app) or {}).get("indices") or {}).get("Nifty 500") or [])
        watch = [r for r in (datasets.get("watchlist") or {}).get("rows", []) if r.get("symbol") in n500][:10]
        if watch:
            storage.put_json(WATCHLIST, {"day": watch[0]["day"], "rows": watch}, store=trader or storage.backend())
    except Exception as err:  # noqa: BLE001 - the brief then goes out without its watchlist
        print(f"watchlist failed: {err}")
        failed.append("watchlist")
    try:  # only fresh lakehouse data counts as today's: never re-date old rows (14 Dec)
        if {"watchlist", "deals"} & set(failed) or guard.stopped(gstore, day.isoformat()):
            raise RuntimeError("the lakehouse data is not today's")
        storage.put_json(POOL_INPUTS, pool_inputs(day, datasets, n500, query), store=trader or storage.backend())
    except Exception as err:  # noqa: BLE001 - the pools then wait, and decide on the last file they find
        print(f"pool inputs failed: {err}")
        failed.append("pool inputs")
    globe = world(day)  # world vs India chart; if every index fails, keep the last good copy
    if not globe["series"]:
        globe = {**((previous or {}).get("world") or {}), "failed": globe["failed"]}
    failed += [f"world: {n}" for n in globe["failed"]]
    try:  # today's Telegram messages, read from the state bucket, so the morning brief is in the app by 08:50
        feed = live.feed_today(trader or storage.backend(), day.isoformat())
    except Exception as err:  # noqa: BLE001 - the lakehouse feed still shows
        print(f"today's feed failed: {err}")
        failed.append("feed today")
        feed = []
    try:  # NSE's trading holidays, for the Desk's holiday card: the phone checks today against the list
        closed = [{"day": h["date"], "name": h.get("description") or "NSE holiday"} for h in holidays()
                  if h.get("holiday_type") == "TRADING_HOLIDAY" and "NSE" in (h.get("closed_exchanges") or [])]
    except Exception as err:  # noqa: BLE001 - keep the last good list
        print(f"holidays failed: {err}")
        failed.append("holidays")
        closed = (previous or {}).get("holidays") or []
    near = home(book, previous=(previous or {}).get("home"))  # Close to home chart; failed series keep their last copy
    failed += [f"markets: {m}" for m in missing] + [f"index: {i}" for i in index_failed]
    failed += [f"close to home: {n}" for n in near["failed"]]
    count = len(datasets)
    for name in LATER:  # a failed one is not in datasets, so its last file stays
        rows = datasets.pop(name, None)
        if rows:
            storage.put_json(f"app/data/{name}.json", rows, store=app)
    payload = {"updated_at": datetime.now(IST).isoformat(timespec="seconds"), "datasets": datasets,
               "markets": markets.rows(book), "pools": pools, "charts": charts,
               "world": {"days": globe.get("days", []), "series": globe.get("series", {})},
               "home": {"days": near["days"], "series": near["series"]}, "feed_today": feed, "holidays": closed, "failed": failed,
               "rehearsal": storage.showing_rehearsal(), "rules": rules.all_rules()}
    storage.put_json(DESK, payload, store=app)
    size, before = (len(json.dumps(x, ensure_ascii=False).encode()) for x in (payload, previous))
    if size > WARN_BYTES >= before:
        try:
            telegram.notify(f"⚠️ The app's data file has grown to {size / 1e6:.1f} MB. Past about 5 MB, phones stop saving a copy for "
                            "when the network fails. Ask Claude to trim it.")
        except Exception as err:  # noqa: BLE001 - the data is already saved
            print(f"telegram failed: {err}")
    return {"mb": round(size / 1e6, 2), "datasets": count, "markets": len(payload["markets"]), "failed": failed}


if __name__ == "__main__":
    print(json.dumps(build(datetime.now(IST).date(), storage.S3(os.environ["UPX_APP_BUCKET"]))))

"""The morning brief, 08:40 IST on trading days (dummy money; context only, never advice). Times are India time.

  Market     Nifty 50 and Sensex at the last close (with its day), India VIX with its level and the code's risk per
             trade for that VIX (trader/risk.py), yesterday's FII and DII cash flows (Upstox)
  Overnight  S&P 500, Nasdaq 100 and Nikkei 225 (Upstox daily closes, each with its day), USD/INR (Coinbase) and
             gold 999 (IBJA), and the five Indian ADRs' last US move (Yahoo; % only, since an ADR is 2 or 3 shares)
  Today      results due today (NSE's calendar, saved the evening before) and yesterday's biggest bulk and block deals (the 19:30 NSE job)
  Stocks to watch   gold.watchlist's top Nifty 500 names (saved by the 20:05 export, brief/watchlist.json), each
             with its reason and what today adds (results, an ADR move, a big deal)
  Read       one plain line from the facts above

Each section is tried on its own: one failing source leaves the rest of the brief. The brief is also saved as
brief/<day>.json. From 28 Dec the intraday AI gets today_notes: the results and big
deals of the stocks on its list, not the rest (review 2).

  python -m trader.brief
"""
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

from appdata import markets
from core import http, nse, storage, upstox
from trader import risk, telegram

log = logging.getLogger("upx")
MIN_DEAL_RS = 1e7  # deals under ₹1 crore are left out
SHOW = 5
# India VIX levels, the same ranges as O1 in docs/STRATEGIES.md and the app's top-bar dot: (below, word, range)
VIX_LEVELS = [(15, "calm", "under 15"), (20, "normal", "15-20"), (25, "nervous", "20-25"), (float("inf"), "fearful", "over 25")]
OVERNIGHT = {"S&P 500": markets.WORLD["S&P 500"], "Nasdaq 100": markets.WORLD["Nasdaq 100"],
             "Nikkei 225": markets.WORLD["Nikkei 225"]}
ADRS = {"INFY": "INFY", "HDB": "HDFCBANK", "IBN": "ICICIBANK", "WIT": "WIPRO", "RDY": "DRREDDY"}  # ADR: NSE stock
WATCHLIST = "brief/watchlist.json"


def vix_level(v):
    return next((word, rng) for below, word, rng in VIX_LEVELS if v < below)


def _crore(v, sign=True):
    return ("-" if v < 0 else "+" if sign and v > 0 else "") + f"₹{abs(v):,} cr"


def _cr(rupees, sign=True):
    return _crore(round(rupees / 1e7), sign)


def _pct(v):
    return f"{v:+.2f}%"


def _dm(day):
    d = datetime.fromisoformat(str(day)[:10])
    return f"{d.day} {d:%b}"


def _flows(ux):
    parts, day = [], None
    for who in ("fii", "dii"):
        try:
            f = upstox.latest_flow(ux.flows(who, "NSE_EQ|CASH"))
        except (RuntimeError, upstox.UpstoxError) as err:
            log.warning("%s flows unavailable: %s", who, err)
            f = None
        if f:
            parts.append(f"{who.upper()} {_crore(f['net_cr'])}")
            day = f["day"]
    return " · ".join(parts) + f" ({_dm(day)})" if parts else ""


def _deals(store, today):
    """Yesterday's deals of ₹1 crore+, biggest first: a deal listed twice (in one list or in both) counts once, and
    one client's deals in a stock on one side are joined. [(symbol, client, side, value_rs, count)], day."""
    for back in range(1, 8):  # the last trading day with saved deals
        d = (today - timedelta(days=back)).isoformat()
        bulk = storage.get_json(f"nse/{d}/bulk.json", store=store)
        if bulk is None:
            continue
        rows = bulk + (storage.get_json(f"nse/{d}/block.json", [], store=store) or [])
        unique = {(r["symbol"], r["client"], r["side"], r.get("qty"), r.get("price")) for r in rows}
        joined = {}
        for sym, client, side, qty, price in unique:
            v = joined.setdefault((sym, client, side), [0.0, 0])
            v[0] += (qty or 0) * (price or 0)
            v[1] += 1
        big = sorted(((*k, v, n) for k, (v, n) in joined.items() if v >= MIN_DEAL_RS), key=lambda r: -r[3])
        return big, d
    return [], None


def _deal_text(sym, client, side, value, n):
    return f"{sym}: {client} {'bought' if side == 'BUY' else 'sold'} {_cr(value, sign=False)}" + (f" ({n} deals)" if n > 1 else "")


def today_notes(store, today, per_stock=2):
    """{symbol: [notes]} for the intraday AI: results due today and the last session's biggest deals of ₹1 crore+."""
    out = {s: ["results due today"] for s in nse.results_due(today, store)}
    deals, day = _deals(store, today)
    count = {}
    for sym, client, side, value, _n in deals:  # biggest first
        count[sym] = count.get(sym, 0) + 1
        if count[sym] <= per_stock:
            out.setdefault(sym, []).append(f"big deal {_dm(day)}: {client} {'bought' if side == 'BUY' else 'sold'} {_cr(value, sign=False)}")
    return out


def _overnight(ux, today):
    out = []
    for name, key in OVERNIGHT.items():
        try:
            c = ux.historical_candles(key, "days", 1, today - timedelta(days=10), today)[-2:]
            out.append({"name": name, "pct": round((c[-1]["close"] / c[-2]["close"] - 1) * 100, 2), "day": c[-1]["ts"][:10]})
        except Exception as err:  # noqa: BLE001 - one market missing leaves the others
            log.warning("overnight %s unavailable: %s", name, err)
    return out


def _adrs(yahoo):
    out = []
    for adr, stock in ADRS.items():
        try:
            (d0, c0), (d1, c1) = sorted(yahoo(adr).items())[-2:]
            out.append({"adr": adr, "stock": stock, "pct": round((c1 / c0 - 1) * 100, 2), "day": d1})
        except Exception as err:  # noqa: BLE001
            log.warning("ADR %s unavailable: %s", adr, err)
    return out


def _rupee_and_gold(get):
    out = {}
    try:
        out["usdinr"] = float(json.loads(get("GET", markets.COINBASE_URL, timeout=20))["data"]["rates"]["INR"])
    except Exception as err:  # noqa: BLE001
        log.warning("USD/INR unavailable: %s", err)
    try:
        out["gold"] = markets.parse_ibja(get("GET", markets.IBJA_URL, timeout=25).decode("utf-8", "replace"))["gold999"]
    except Exception as err:  # noqa: BLE001
        log.warning("IBJA unavailable: %s", err)
    return out


def _closed(day, holidays):
    return day.weekday() >= 5 or any(h.get("date") == day.isoformat() and h.get("holiday_type") == "TRADING_HOLIDAY"
                                     and "NSE" in (h.get("closed_exchanges") or []) for h in holidays)


def last_session(today, holidays):
    """The last NSE trading day before today. The brief dates Nifty's move by this, not by the quote's time:
    before 09:15 Upstox stamps the index quote with today's time although the move is yesterday's (3 Dec 2026)."""
    day = today - timedelta(days=1)
    while _closed(day, holidays):
        day -= timedelta(days=1)
    return day


def run(now=None, store=None, ux=upstox, tg=telegram, get=http.request,
        yahoo=lambda sym: markets.yahoo_closes(sym, rng="5d")):
    now = now or datetime.now(nse.IST).replace(tzinfo=None)
    today = now.date()
    holidays = ux.holidays()
    if _closed(today, holidays):
        return {"skipped": "no trading today"}
    store = store or storage.backend()
    saved = {"day": today.isoformat()}
    lines = [f"🌅 {today:%a} {today.day} {today:%b}", "Context only, not advice.", "", "Market"]

    idx = ux.instruments()["index"]
    keys = {"nifty": idx.get("Nifty 50"), "sensex": markets.INDICES["sensex"], "vix": idx.get("India VIX")}
    try:
        q = ux.quotes([k for k in keys.values() if k])
    except Exception as err:  # noqa: BLE001
        log.warning("quotes unavailable: %s", err)
        q = {}
    nifty, sensex, vix = (q.get(keys[k]) for k in ("nifty", "sensex", "vix"))
    last_day = last_session(today, holidays).isoformat()

    def move(x):
        return x["net_change"] / (x["last_price"] - x["net_change"]) * 100

    if nifty:
        saved["nifty"] = {"close": nifty["last_price"], "pct": round(move(nifty), 2), "day": last_day}
        lines.append(f"Nifty {nifty['last_price']:,.0f} ({_pct(move(nifty))}{f' on {_dm(last_day)}' if last_day else ''})"
                     + (f" · Sensex {sensex['last_price']:,.0f} ({_pct(move(sensex))})" if sensex else ""))
    if vix:
        word, rng = vix_level(vix["last_price"])
        saved["vix"] = {"value": vix["last_price"], "level": word, "risk_pct": risk.risk_pct_for_vix(vix["last_price"]) if risk.POOLS["intraday"]["vix_scaled"]
                        else risk.POOLS["intraday"]["risk_pct"]}
        lines.append(f"India VIX {vix['last_price']:.2f}, {word} ({rng}) · the code's risk today: "
                     f"{saved['vix']['risk_pct']:g}% a trade")
    flows = _flows(ux)
    if flows:
        lines.append(flows)

    night, adrs, fx = _overnight(ux, today), _adrs(yahoo), _rupee_and_gold(get)
    saved.update(overnight=night, adrs=adrs, **fx)
    over = []
    if night:
        over.append(" · ".join(f"{o['name']} {_pct(o['pct'])} ({_dm(o['day'])})" for o in night))
    if fx:
        parts = ([f"USD/INR ₹{fx['usdinr']:.2f}"] if "usdinr" in fx else []) + \
                ([f"Gold 999 ₹{fx['gold'][0]:,.0f}/g (IBJA, {_dm(fx['gold'][1])})"] if "gold" in fx else [])
        over.append(" · ".join(parts))
    if adrs:
        named = [a["stock"] if a["adr"] == a["stock"] else f"{a['stock']} ({a['adr']})" for a in adrs]
        over.append(f"ADRs ({_dm(adrs[0]['day'])}, US): " + " · ".join(f"{n} {_pct(a['pct'])}" for n, a in zip(named, adrs)))
    if over:
        lines += ["", "Overnight"] + over

    results = nse.results_due(today, store)
    deals, deals_day = _deals(store, today)
    saved.update(results=results, deals=[dict(zip(("symbol", "client", "side", "value_rs", "deals"), d)) for d in deals])
    todays = []
    if results:
        more = f" +{len(results) - SHOW} more" if len(results) > SHOW else ""
        todays.append(f"Results today ({len(results)}): {', '.join(results[:SHOW])}{more}")
    if deals:
        todays += [f"Big deals ({_dm(deals_day)}):"] + [_deal_text(*d) for d in deals[:3]]
    if todays:
        lines += ["", "Today"] + todays

    watch = storage.get_json(WATCHLIST, store=store) or {}
    if watch.get("rows") and (not last_day or watch.get("day", "") >= last_day):  # never an older session's list
        adr_of = {a["stock"]: a["pct"] for a in adrs}
        deal_of = {}
        for sym, _client, side, value, _n in deals:
            deal_of.setdefault(sym, f"big deal: {'bought' if side == 'BUY' else 'sold'} {_cr(value, sign=False)}")
        saved["watch"] = []
        for r in watch["rows"]:
            extra = (["results today"] if r["symbol"] in results else []) + \
                    ([f"ADR {_pct(adr_of[r['symbol']])}"] if r["symbol"] in adr_of else []) + \
                    ([deal_of[r["symbol"]]] if r["symbol"] in deal_of else [])
            saved["watch"].append({"symbol": r["symbol"], "why": "; ".join([r.get("reason") or ""] + extra).strip("; ")})
        lines += ["", f"Stocks to watch (from {_dm(watch['day'])}'s close)"]
        lines += [f"{i}. {w['symbol']}: {w['why']}" for i, w in enumerate(saved["watch"][:SHOW], 1)]
        if len(saved["watch"]) > SHOW:
            lines.append(f"+{len(saved['watch']) - SHOW} more in the app (Markets)")

    read = []
    us = next((o for o in night if o["name"] == "S&P 500"), None)
    if us:
        read.append(f"overnight US {'up' if us['pct'] > 0 else 'down' if us['pct'] < 0 else 'flat'}")
    if vix:
        read.append(f"VIX {saved['vix']['level']}")
    if nifty:
        m = move(nifty)
        read.append(f"Nifty {'rose' if m > 0 else 'fell'} {abs(m):.2f}%{f' on {_dm(last_day)}' if last_day else ''}")
    if read:
        lines += ["", "Read: " + "; ".join(read) + "."]

    text = "\n".join(lines)
    saved["text"] = text
    storage.put_json(f"brief/{today.isoformat()}.json", saved, store=store)
    tg.send(text)
    return {"lines": len(lines), "results_today": len(results), "watch": len(saved.get("watch") or [])}


if __name__ == "__main__":
    print(json.dumps(run()))

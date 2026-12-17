"""Today's market values for the app's Markets tab, each with its change from the previous saved day.

Sources (owner's choice, 27 Nov): Upstox for Nifty 50, Sensex and India VIX; IBJA for gold and silver (the
closing PM rate of the latest day it published); Coinbase for USD/INR (live, indicative) with MoneyConvert as
backup; Upstox's Mumbai fuel pages for petrol, diesel and CNG, checked against Goodreturns' (from 17 Dec: Upstox's
petrol page swung between ₹111.21 and ₹113.18 while pumps stayed at ₹111.21; when the two differ the app shows
Goodreturns' price and says what Upstox said);
Massive for Accenture's last US close (key in /upx/massive-api-key, added by the owner 28 Nov). We keep no history from the sources: the export
saves each value with its day, and the app shows the change from the previous saved day (none on the first day).
A source that fails keeps its last good value and date.
"""

import json
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo
from datetime import date, datetime, timedelta, timezone

from core import http, ssm, upstox

INDICES = {"nifty50": "NSE_INDEX|Nifty 50", "sensex": "BSE_INDEX|SENSEX", "vix": "NSE_INDEX|India VIX"}
# World vs India chart (owner's choice, 28 Nov): five years of daily closes, all from Upstox.
WORLD = {"Nifty 50": "NSE_INDEX|Nifty 50", "Sensex": "BSE_INDEX|SENSEX", "S&P 500": "GLOBAL_INDEX|^GSPC",
         "Nasdaq 100": "GLOBAL_INDEX|IXIX", "Nikkei 225": "GLOBAL_INDEX|^N225", "Hang Seng": "GLOBAL_INDEX|^HSI",
         "FTSE 100": "GLOBAL_INDEX|^FTSE"}
# Close to home chart (owner, 2 Dec; as in the old stocks_lakehouse app): five years of Yahoo daily closes, one
# series at a time. Gold and silver are world prices in US$ per troy ounce, turned into ₹ per gram / per kg with
# that day's USD/INR and scaled so the last point equals today's IBJA rate (that gap is import duty and the local
# premium). Nifty 50 and Sensex come from the World vs India series.
HOME = {"Gold 999": "GC=F", "Silver 999": "SI=F", "USD/INR": "INR=X", "Accenture": "ACN"}
HOME_IBJA = {"Gold 999": ("gold999", 1), "Silver 999": ("silver999", 1000)}  # grams per unit of the IBJA rate
YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range={}&interval=1d"
OZ = 31.1035  # grams in a troy ounce
FUEL = {"petrol": "petrol", "diesel": "diesel", "cng": "cng"}
FUEL_URL = "https://upstox.com/{0}-price/{0}-price-in-mumbai/"
GOODRETURNS_URL = "https://www.goodreturns.in/{0}-price-in-mumbai.html"
IBJA_URL = "https://www.ibjarates.com/"
COINBASE_URL = "https://api.coinbase.com/v2/exchange-rates?currency=USD"
MONEYCONVERT_URL = "https://cdn.moneyconvert.net/api/latest.json"
MASSIVE_URL = "https://api.massive.com/v2/aggs/ticker/ACN/prev?adjusted=true&apiKey={}"
MASSIVE_KEY = "/upx/massive-api-key"
LABELS = {"nifty50": ("Nifty 50", "points"), "sensex": ("Sensex", "points"), "vix": ("India VIX", "index"),
          "gold999": ("Gold 999", "₹ / 1 g"), "silver999": ("Silver 999", "₹ / 1 kg"),
          "usdinr": ("USD/INR", "₹ per $1, indicative"),
          "petrol": ("Petrol", "₹ / 1 L"), "diesel": ("Diesel", "₹ / 1 L"), "cng": ("CNG", "₹ / 1 kg"),
          "acn": ("Accenture (NYSE)", "$ per share, last US close")}
IST = timezone(timedelta(hours=5, minutes=30))
SCRAPED = ("gold999", "silver999", "petrol", "diesel", "cng")
BAND = 0.15  # a scraped price more than 15% from the last good one is a misread page, not a real move

_IBJA_ROW = re.compile(r"(\d{2})/(\d{2})/(\d{4})" + r"\s+(\d{4,7})" * 7)
_GOODRETURNS = re.compile(r"price in Mumbai stands at ₹ ?([\d,]+(?:\.\d+)?) per (?:litre|kg)")
_FUEL = re.compile(r"on \w+ , (\d{1,2} \w+ \d{4}) , stands at ₹ ([\d,.]+) per (?:litre|kg)")


def _text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", " ", html)))


def parse_ibja(html):
    """{"gold999": (₹ per gram, day), "silver999": (₹ per kg, day)} from IBJA's two tables (AM, then PM) of
    date, gold 999, 995, 916, 750, 585, silver 999, platinum 999 (gold per 10 g, silver per kg)."""
    rows = {}
    for m in _IBJA_ROW.finditer(_text(html)):
        day = f"{m[3]}-{m[2]}-{m[1]}"
        rows[day] = (int(m[4]), int(m[9]))  # a day's PM row comes after its AM row, so it wins
    if not rows:
        raise ValueError("IBJA page had no rate rows")
    day = max(rows)
    gold10, silver = rows[day]
    return {"gold999": (round(gold10 / 10, 2), day), "silver999": (float(silver), day)}


def parse_fuel(html):
    """(price, day) from an Upstox Mumbai fuel page."""
    m = _FUEL.search(_text(html))
    if not m:
        raise ValueError("fuel page had no 'stands at' line")
    return float(m[2].replace(",", "")), datetime.strptime(m[1], "%d %B %Y").date().isoformat()


def parse_goodreturns(html):
    """Today's price from a Goodreturns Mumbai fuel page ("Today's petrol price in Mumbai stands at ₹111.21 per litre")."""
    m = _GOODRETURNS.search(_text(html))
    if not m:
        raise ValueError("Goodreturns page had no 'stands at' line")
    return float(m[1].replace(",", ""))


def fetch_all(fetch=http.request, quotes=upstox.quotes, massive_key=lambda: ssm.get(MASSIVE_KEY)):
    """({item: {value, as_of, source}}, [items that failed]). Each source is tried on its own."""
    vals, failed = {}, []

    def take(item, value, as_of, source):
        vals[item] = {"value": value, "as_of": as_of, "source": source}

    try:
        q = quotes(list(INDICES.values()))
    except Exception:  # noqa: BLE001 - Upstox down: the indices keep their last good values
        q = {}
    for item, key in INDICES.items():
        if key in q:
            take(item, q[key]["last_price"], q[key]["timestamp"][:10], "Upstox")
    try:
        for item, (value, day) in parse_ibja(fetch("GET", IBJA_URL, timeout=25).decode("utf-8", "replace")).items():
            take(item, value, day, "IBJA")
    except Exception:  # noqa: BLE001 - one source failing must not stop the others
        pass
    try:
        rate = json.loads(fetch("GET", COINBASE_URL, timeout=20))["data"]["rates"]["INR"]
        take("usdinr", round(float(rate), 4), datetime.now(IST).date().isoformat(), "Coinbase")
    except Exception:  # noqa: BLE001 - backup below
        try:
            d = json.loads(fetch("GET", MONEYCONVERT_URL, timeout=20))
            take("usdinr", round(float(d["rates"]["INR"]), 4), d["ts"][:10], "MoneyConvert")
        except Exception:  # noqa: BLE001
            pass
    for item, slug in FUEL.items():
        up = good = None
        try:
            up = parse_fuel(fetch("GET", FUEL_URL.format(slug), timeout=25).decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            pass
        try:
            good = parse_goodreturns(fetch("GET", GOODRETURNS_URL.format(slug), timeout=25).decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            pass
        if up and (good is None or abs(up[0] - good) < 0.005):
            take(item, up[0], up[1], "Upstox")
        elif good is not None:
            take(item, good, datetime.now(IST).date().isoformat(),
                 f"Goodreturns; Upstox says ₹{up[0]:.2f}" if up else "Goodreturns")
    try:  # Massive's previous US close for Accenture; the key never reaches the logs
        bar = json.loads(fetch("GET", MASSIVE_URL.format(massive_key()), timeout=20,
                               log_url=MASSIVE_URL.format("<key>")))["results"][0]
        take("acn", bar["c"], datetime.fromtimestamp(bar["t"] / 1000, timezone.utc).date().isoformat(), "Massive")
    except Exception:  # noqa: BLE001
        pass
    return vals, [i for i in LABELS if i not in vals]


def update(book, today):
    """The saved book {item: {value, as_of, prev, prev_as_of, source}} with today's values merged in."""
    book = {k: dict(v) for k, v in (book or {}).items()}
    for item, new in today.items():
        old = book.get(item)
        if old and item in SCRAPED and abs(new["value"] - old["value"]) > BAND * old["value"]:
            continue
        if not old:
            book[item] = {**new, "prev": None, "prev_as_of": None}
        elif new["as_of"] > old["as_of"]:
            book[item] = {**new, "prev": old["value"], "prev_as_of": old["as_of"]}
        elif new["as_of"] == old["as_of"]:
            book[item] = {**old, "value": new["value"], "source": new["source"]}
    return book


def rows(book):
    """The app's rows, in display order: change ₹ and % from the previous saved day (None on the first day)."""
    out = []
    for item, (label, unit) in LABELS.items():
        b = book.get(item)
        if not b:
            continue
        chg = round(b["value"] - b["prev"], 2) if b["prev"] is not None else None
        pct = round(chg / b["prev"] * 100, 2) if chg is not None and b["prev"] else None
        out.append({"item": item, "label": label, "unit": unit, "value": b["value"], "as_of": b["as_of"],
                    "prev": b["prev"], "prev_as_of": b["prev_as_of"], "change": chg, "change_pct": pct,
                    "source": b["source"]})
    return out


def world(today, candles=upstox.historical_candles, indices=WORLD):
    """{days, series: {index: [close or None per day]}, failed}: markets close on different holidays, so
    every index is lined up on one list of days (short for the phone to download)."""
    start = date(today.year - 5, today.month, today.day if (today.month, today.day) != (2, 29) else 28)
    closes, failed = {}, []
    for name, key in indices.items():
        try:
            closes[name] = {r["ts"][:10]: r["close"] for r in candles(key, "days", 1, start, today)}
        except Exception as err:  # noqa: BLE001 - one index failing leaves the others on the chart
            print(f"world {name} failed: {err}")
            failed.append(name)
    days = sorted({d for c in closes.values() for d in c})
    return {"days": days, "series": {n: [c.get(d) for d in days] for n, c in closes.items()}, "failed": failed}


def yahoo_closes(symbol, fetch=http.request, rng="5y"):
    """{YYYY-MM-DD (the exchange's own date): close} for Yahoo's daily candles over rng ("5y", "5d")."""
    res = json.loads(fetch("GET", YAHOO_URL.format(quote(symbol, safe=""), rng), headers={"Accept": "application/json"}))
    res = res["chart"]["result"][0]
    tz = ZoneInfo((res.get("meta") or {}).get("exchangeTimezoneName") or "UTC")
    closes = res["indicators"]["quote"][0]["close"]
    return {datetime.fromtimestamp(ts, tz).date().isoformat(): round(c, 2) for ts, c in zip(res.get("timestamp") or [], closes)
            if c is not None}


def close_to_home(book, fetch=http.request, previous=None):
    """{days, series: {name: [value or None per day]}, failed} for the Close to home chart. A series that fails
    keeps its copy from the last run (previous); gold and silver need USD/INR to be turned into rupees."""
    raw, failed = {}, []
    for name, sym in HOME.items():
        try:
            raw[name] = yahoo_closes(sym, fetch)
        except Exception as err:  # noqa: BLE001 - one series failing leaves the others on the chart
            print(f"close to home {name} failed: {err}")
            failed.append(name)
    fx = sorted((raw.get("USD/INR") or {}).items())
    out = {k: v for k, v in raw.items() if k not in HOME_IBJA}
    for name, (item, grams) in HOME_IBJA.items():
        if name not in raw:
            continue
        if not fx:
            failed.append(name)
            continue
        conv, j, rate = {}, 0, None
        for day, usd in sorted(raw[name].items()):  # each day at that day's USD/INR, or the latest before it
            while j < len(fx) and fx[j][0] <= day:
                rate, j = fx[j][1], j + 1
            if rate:
                conv[day] = usd * rate / OZ * grams
        ibja = ((book or {}).get(item) or {}).get("value")
        k = ibja / conv[max(conv)] if ibja and conv else 1
        out[name] = {d: round(v * k, 2) for d, v in conv.items()}
    old = previous or {}
    for name in failed:
        vals = (old.get("series") or {}).get(name)
        if vals:
            out[name] = {d: v for d, v in zip(old.get("days") or [], vals) if v is not None}
    days = sorted({d for c in out.values() for d in c})
    return {"days": days, "series": {n: [out[n].get(d) for d in days] for n in HOME if n in out}, "failed": failed}

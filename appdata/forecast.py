"""Daily price forecasts for every proposed trade and holding, kept only to compare with what happened.

Runs in the 20:05 IST lakehouse start, after the pipelines and before the app's data:
  python -m appdata.forecast   (needs UPX_STATE_BUCKET, DATABRICKS_HOST, DATABRICKS_TOKEN; Upstox token from SSM)

What gets a forecast (Databricks ai_forecast, version 2, 80% band), made once per day:
  intraday     the AI's trades of the day that were filled (from 14 Dec: not vetoed or expired signals) and the
               best intraday shadow's first 5 trades, from the proposal
               time to the 15:15 exit, on 5-minute bars (the 5 trading days before plus the day, cut at the
               proposal time, so a forecast never sees what came after it)
  swing        AI holdings, buy and sell plans, and the best swing shadow's holdings: 10 trading days ahead
  long-term    the same for the long-term pool: 20 trading days ahead
  on every close the lakehouse has for the stock (daily) or every bar fetched (intraday).
Gaps (nights, weekends, holidays) are renumbered into one even series, so the model sees trading time only.

Tables: upx.gold.forecasts (one row per forecast step; a day's run replaces that day's rows) and the view
upx.gold.forecast_points (each step with its actual price and scores). The trading AI and the shadows never
read either (tests/test_forecast.py fails if trader/ or shadows/ mention them).
"""

import json
import os
from datetime import datetime, time, timedelta, timezone

from appdata import sql
from core import storage, upstox

IST = timezone(timedelta(hours=5, minutes=30))
TABLE, VIEW = "upx.gold.forecasts", "upx.gold.forecast_points"
STEPS = {"swing": 10, "long_term": 20}  # trading days ahead
BAR = timedelta(minutes=5)
LAST_BAR = time(15, 10)  # the bar ending at 15:15, the intraday forced exit
END = datetime(2100, 1, 1)  # the renumbered series ends just before this (any far date works)
SHADOW_INTRADAY = 5  # the best intraday shadow's first trades of the day

COLUMNS = ("made_on, pool, source, ref, symbol, side, stop, target, start_at, start_price, unit, step, last_step, "
           "target_at, forecast, lower, upper, actual")
CREATE = f"""CREATE TABLE IF NOT EXISTS {TABLE} (
  made_on DATE, pool STRING, source STRING, ref STRING, symbol STRING, side STRING, stop DOUBLE, target DOUBLE,
  start_at STRING, start_price DOUBLE, unit STRING, step INT, last_step INT, target_at STRING,
  forecast DOUBLE, lower DOUBLE, upper DOUBLE, actual DOUBLE)
COMMENT 'Price forecasts (ai_forecast v2) for proposed trades and holdings, one row per step. For comparison only: the trading AI never reads this.'"""


def lit(v):
    """A SQL literal; text is quoted with any quote doubled, so a name can never break the statement."""
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return repr(float(v)) if isinstance(v, float) else str(v)
    return "'" + str(v).replace("'", "''") + "'"


def _at(day, t):
    """A proposal time as a datetime in India time: full ISO text, or "HH:MM" on that day."""
    s = str(t).replace(" ", "T")
    at = datetime.fromisoformat(s if "T" in s else f"{day}T{s[:5]}:00")
    return at if at.tzinfo else at.replace(tzinfo=IST)


def before(bars, at):
    """Only the bars that had finished by the proposal time (a bar is labelled by its start)."""
    return [b for b in bars if datetime.fromisoformat(b["ts"]) + BAR <= at]


def intraday_steps(last):
    """5-minute steps from the last bar seen to the bar ending at the 15:15 exit."""
    exit_bar = datetime.combine(last.date(), LAST_BAR, last.tzinfo)
    return max(0, (exit_bar - last) // BAR)


def step_time(last, k):
    """The time step k's price is read: the close of the k-th bar after the last one seen."""
    return (last + (k + 1) * BAR).strftime("%Y-%m-%dT%H:%M")


def renumber(bars):
    """[(timestamp text, close)] on one even 5-minute line ending just before END (gaps removed)."""
    n = len(bars)
    return [((END - (n - i) * BAR).strftime("%Y-%m-%d %H:%M:%S"), b["close"]) for i, b in enumerate(bars)]


def _final(v):
    if isinstance(v, str):
        try:
            return json.loads(v) or {}
        except ValueError:
            return {}
    return v or {}


def targets(day, events, states, ledgers, best_ledger, best_variant, shadow_trades):
    """Everything to forecast today, one row per (pool, source, ref). Daily start prices come from the close."""
    out = {}

    def add(pool, source, ref, symbol, side, stop=None, target=None, start_at=None, start_price=None):
        out[(pool, source, ref)] = {"pool": pool, "source": source, "ref": ref, "symbol": symbol, "side": side,
                                    "stop": stop, "target": target, "start_at": start_at, "start_price": start_price}

    filled = {e.get("review_id") for e in events if e.get("pool") == "intraday" and e.get("event") == "fill"}
    for e in events:
        if e.get("pool") == "intraday" and e.get("event") == "review" and e.get("entry") and e["review_id"] in filled:
            add("intraday", "ai", e["review_id"], e["symbol"], e.get("side"), e.get("stop"), e.get("target"),
                _at(day, e["at_ist"]).isoformat(), e["entry"])
    for t in sorted(shadow_trades, key=lambda t: t["entry_time"])[:SHADOW_INTRADAY]:
        add("intraday", "shadow", f"{best_variant} {t['entry_time']}", t["symbol"], t.get("side"),
            start_at=_at(day, t["entry_time"]).isoformat(), start_price=t.get("entry"))
    for pool in STEPS:
        held = {}
        for sym, p in sorted(((states.get(pool) or {}).get("positions") or {}).items()):
            held[sym] = f"{sym} {(p.get('opened_at') or str(day))[:10]}"
            add(pool, "ai", held[sym], sym, "BUY", p.get("stop"), p.get("target"))
        for e in (e for e in events if e.get("pool") == pool and e.get("event") == "decision"):
            final = _final(e.get("final"))
            for b in final.get("buys") or []:
                add(pool, "ai", held.get(b["symbol"], f"{b['symbol']} {day}"), b["symbol"], "BUY", b.get("stop"), b.get("target"))
            for s in final.get("sells") or []:
                old = out.get((pool, "ai", held.get(s["symbol"], "")), {})
                add(pool, "ai", held.get(s["symbol"], f"{s['symbol']} {day}"), s["symbol"], "SELL", old.get("stop"), old.get("target"))
        lid = best_ledger.get(pool)
        for sym, h in sorted(((ledgers.get(lid) or {}).get("holdings") or {}).items()):
            add(pool, "shadow", f"{lid} {h.get('day')}", sym, "BUY", h.get("stop"))
    return list(out.values())


def clear_sql(day, unit):
    return f"DELETE FROM {TABLE} WHERE made_on = DATE'{day}' AND unit = '{unit}'"


def _values(rows):
    return ",\n  ".join("(" + ", ".join(lit(v) for v in r) + ")" for r in rows)


def daily_sql(day, items):
    """One ai_forecast call for every swing and long-term item, on every close up to the day."""
    t = _values([(i["pool"], i["source"], i["ref"], i["symbol"], i["side"], i["stop"], i["target"]) for i in items])
    far = (END + timedelta(days=max(STEPS.values()))).date()
    return f"""INSERT INTO {TABLE} ({COLUMNS})
WITH t AS (SELECT * FROM VALUES
  {t}
  AS t(pool, source, ref, symbol, side, stop, target)),
h AS (SELECT t.*, e.close, CAST(row_number() OVER (PARTITION BY t.pool, t.source, t.ref ORDER BY e.day DESC) AS INT) AS back
      FROM t JOIN upx.silver.nse_eq_daily e ON e.symbol = t.symbol AND e.series = 'EQ' AND e.day <= DATE'{day}'),
obs AS (SELECT concat_ws('|', pool, source, ref) AS k, date_sub(DATE'{END.date()}', back) AS ds, close FROM h),
f AS (SELECT * FROM ai_forecast(TABLE(obs), horizon => '{far}', time_col => 'ds', value_col => 'close',
        group_col => 'k', prediction_interval_width => 0.8, frequency => 'D', version => '2'))
SELECT DATE'{day}', h.pool, h.source, h.ref, h.symbol, h.side, CAST(h.stop AS DOUBLE), CAST(h.target AS DOUBLE),
       CAST(NULL AS STRING), h.close, 'day', CAST(datediff(f.ds, DATE'{END.date() - timedelta(days=1)}') AS INT),
       CASE h.pool {" ".join(f"WHEN '{p}' THEN {n}" for p, n in STEPS.items())} END, CAST(NULL AS STRING),
       f.close_forecast, f.close_lower, f.close_upper, CAST(NULL AS DOUBLE)
FROM f JOIN h ON h.back = 1 AND concat_ws('|', h.pool, h.source, h.ref) = f.k
WHERE datediff(f.ds, DATE'{END.date() - timedelta(days=1)}') <= CASE h.pool {" ".join(f"WHEN '{p}' THEN {n}" for p, n in STEPS.items())} END"""


def intraday_sql(day, items, observed, actuals):
    """items: [{k, ..., start_at, start_price, last_step, last_at}]; observed: [(k, ts text, close)];
    actuals: [(k, step, at, price)] (none yet when made live). An item already saved today is skipped, so the
    live job and the 20:05 run never save the same forecast twice."""
    t = _values([(i["k"], i["pool"], i["source"], i["ref"], i["symbol"], i["side"], i["stop"], i["target"],
                  i["start_at"], i["start_price"], i["last_step"], i["last_at"]) for i in items])
    obs = _values(observed)
    act = _values(actuals) or "('', 0, '', 0.0)"
    last_obs = (END - BAR).strftime("%Y-%m-%d %H:%M:%S")
    far = (END + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S")
    step = f"CAST((unix_timestamp(f.ts) - unix_timestamp(TIMESTAMP'{last_obs}')) DIV 300 AS INT)"
    return f"""INSERT INTO {TABLE} ({COLUMNS})
WITH t AS (SELECT * FROM VALUES
  {t}
  AS t(k, pool, source, ref, symbol, side, stop, target, start_at, start_price, last_step, last_at)),
raw AS (SELECT * FROM VALUES
  {obs}
  AS raw(k, ts, close)),
obs AS (SELECT k, CAST(ts AS TIMESTAMP) AS ts, CAST(close AS DOUBLE) AS close FROM raw),
act AS (SELECT * FROM VALUES
  {act}
  AS act(k, step, target_at, actual)),
f AS (SELECT * FROM ai_forecast(TABLE(obs), horizon => '{far}', time_col => 'ts', value_col => 'close',
        group_col => 'k', prediction_interval_width => 0.8, frequency => '5min', version => '2'))
SELECT DATE'{day}', t.pool, t.source, t.ref, t.symbol, t.side, CAST(t.stop AS DOUBLE), CAST(t.target AS DOUBLE),
       t.start_at, CAST(t.start_price AS DOUBLE), '5m', {step}, t.last_step,
       date_format(timestampadd(MINUTE, ({step} + 1) * 5, to_timestamp(t.last_at)), "yyyy-MM-dd'T'HH:mm"),
       f.close_forecast, f.close_lower, f.close_upper, CAST(act.actual AS DOUBLE)
FROM f JOIN t ON t.k = f.k LEFT JOIN act ON act.k = f.k AND act.step = {step}
WHERE {step} BETWEEN 1 AND t.last_step
  AND NOT EXISTS (SELECT 1 FROM {TABLE} x WHERE x.made_on = DATE'{day}' AND x.unit = '5m' AND x.source = t.source
                  AND x.ref = t.ref)"""


def fill_sql(day, rows):
    """The day's intraday actual prices for forecasts saved earlier (the live job runs before they exist)."""
    return f"""MERGE INTO {TABLE} t
USING (SELECT * FROM VALUES
  {_values(rows)}
  AS a(source, ref, step, actual)) a
ON t.made_on = DATE'{day}' AND t.unit = '5m' AND t.source = a.source AND t.ref = a.ref AND t.step = a.step
WHEN MATCHED THEN UPDATE SET t.actual = CAST(a.actual AS DOUBLE)"""


VIEW_SQL = f"""CREATE OR REPLACE VIEW {VIEW}
COMMENT 'Each forecast step with its actual price and scores; for comparison only, the trading AI never reads this.'
AS WITH f AS (SELECT * FROM {TABLE}),
d AS (SELECT symbol, day, close,
             coalesce(abs(prev_close / lag(close) OVER (PARTITION BY symbol ORDER BY day) - 1) > 0.25, false) AS action_day,
             row_number() OVER (PARTITION BY symbol ORDER BY day) AS n
      FROM upx.silver.nse_eq_daily
      WHERE series = 'EQ' AND symbol IN (SELECT DISTINCT symbol FROM {TABLE} WHERE unit = 'day')
        AND day >= (SELECT date_sub(min(made_on), 10) FROM {TABLE})),
daily AS (SELECT f.made_on, f.pool, f.source, f.ref, f.step,
                 max(CASE WHEN c.n = s.n + f.step THEN c.day END) AS target_day,
                 max(CASE WHEN c.n = s.n + f.step THEN c.close END) AS actual,
                 max(c.action_day) AS action
          FROM f JOIN d s ON s.symbol = f.symbol AND s.day = f.made_on
          JOIN d c ON c.symbol = f.symbol AND c.n > s.n AND c.n <= s.n + f.step
          WHERE f.unit = 'day' GROUP BY f.made_on, f.pool, f.source, f.ref, f.step),
p AS (SELECT f.made_on, f.pool, f.source, f.ref, f.symbol, f.side, f.stop, f.target, f.start_at, f.start_price,
             f.unit, f.step, f.last_step, f.forecast, f.lower, f.upper,
             coalesce(f.actual, dl.actual) AS actual, coalesce(dl.action, false) AS action,
             CASE WHEN f.unit = '5m' THEN f.target_at
                  ELSE coalesce(CAST(dl.target_day AS STRING), CAST(element_at(filter(sequence(date_add(f.made_on, 1),
                       date_add(f.made_on, f.step * 2 + 7)), x -> dayofweek(x) NOT IN (1, 7)), f.step) AS STRING)) END AS x,
             f.made_on = min(f.made_on) OVER (PARTITION BY f.pool, f.source, f.ref) AS first,
             f.made_on = max(f.made_on) OVER (PARTITION BY f.pool, f.source, f.ref) AS latest,
             CASE WHEN f.unit = '5m' THEN CASE WHEN f.step = f.last_step THEN 'At exit' WHEN f.step = 6 THEN '30 min'
                                               WHEN f.step = 12 THEN '1 hour' END
                  WHEN f.step IN (1, 5, 10, 20) THEN concat('Day ', f.step) END AS point,
             CASE WHEN f.unit = '5m' THEN CASE WHEN f.step = f.last_step THEN 3 WHEN f.step = 6 THEN 1 WHEN f.step = 12 THEN 2 END
                  ELSE f.step END AS ord
      FROM f LEFT JOIN daily dl USING (made_on, pool, source, ref, step))
SELECT p.*,
       round(abs(forecast - actual) / actual * 100, 3) AS err_pct,
       round(abs(start_price - actual) / actual * 100, 3) AS naive_pct,
       actual BETWEEN lower AND upper AS in_band,
       round((upper - lower) / start_price * 100, 3) AS width_pct,
       sign(forecast - start_price) AS fc_dir, sign(actual - start_price) AS act_dir,
       CASE side WHEN 'BUY' THEN 1 WHEN 'SELL' THEN -1 END AS ai_dir,
       sign(forecast - start_price) = sign(actual - start_price) AND actual <> start_price AS dir_right,
       abs(forecast - actual) < abs(start_price - actual) AS beat
FROM p"""


def _intraday(day, items, bars_for):
    """(items with keys and steps, observed rows, actual rows) for the intraday items with enough history."""
    keep, observed, actuals = [], [], []
    for n, i in enumerate(items):
        at = _at(day, i["start_at"])  # a time without its zone is India time (the engine writes it so)
        bars = bars_for(i["symbol"])
        seen = before(bars, at)
        if len(seen) < 12:
            continue  # too little history (a new listing or a data gap)
        last = datetime.fromisoformat(seen[-1]["ts"])
        steps = intraday_steps(last)
        if not steps:
            continue
        k = f"i{n}"
        keep.append({**i, "start_at": at.isoformat(), "k": k, "last_step": steps, "last_at": last.strftime("%Y-%m-%dT%H:%M")})
        observed += [(k, ts, c) for ts, c in renumber(seen)]
        later = {datetime.fromisoformat(b["ts"]): b["close"] for b in bars}
        actuals += [(k, s, step_time(last, s), later[last + s * BAR]) for s in range(1, steps + 1) if last + s * BAR in later]
    return keep, observed, actuals


def run(day, store, query=sql.query, ux=upstox):
    """Make and save today's forecasts; returns a summary. Each part fails alone."""
    done = {"intraday": 0, "daily": 0, "failed": []}
    query(CREATE)
    events = query(f"""SELECT pool, event, review_id, symbol, side, at_ist, raw:entry::double AS entry,
        raw:stop::double AS stop, raw:target::double AS target, to_json(raw:final) AS final
        FROM upx.silver.trade_events WHERE trade_date = DATE'{day}'
          AND ((pool = 'intraday' AND event IN ('review', 'fill')) OR event = 'decision') ORDER BY written_at""")
    states = {p: storage.get_json(f"state/{p}.json", store=storage.trading(store)) or {} for p in STEPS}
    book = (storage.get_json("shadows/ledgers.json", store=store) or {}).get("ledgers") or {}

    def best(prefix):  # the shadow ledger with the best return, as the app's ★
        ids = [i for i, led in book.items() if prefix(i) and led.get("equity")]
        return max(ids, key=lambda i: book[i]["equity"][-1][1] / book[i]["capital"], default=None)
    best_ledger = {"swing": best(lambda i: not i.startswith(("B", "L"))), "long_term": best(lambda i: i.startswith("L"))}
    top = query(f"SELECT variant FROM upx.gold.shadow_scoreboard WHERE day = DATE'{day}' ORDER BY net_rs DESC LIMIT 1")
    variant = top[0]["variant"] if top else None
    sh = query(f"""SELECT symbol, side, entry_time, entry FROM upx.silver.shadow_trades
        WHERE day = DATE'{day}' AND variant = {lit(variant)} ORDER BY entry_time""") if variant else []
    items = targets(day, events, states, book, best_ledger, variant, sh)
    print(f"to forecast: {len(items)} ({', '.join(sorted({i['pool'] + '/' + i['source'] for i in items}))})")

    keys = upstox.instruments()["eq"]

    def bars_for(symbol):
        key = keys[symbol]["key"]
        bars = ux.historical_candles(key, "minutes", 5, day - timedelta(days=10), day)
        if not any(b["ts"].startswith(str(day)) for b in bars):
            bars += ux.intraday_candles(key, 5)  # today's bars, if the history doesn't have them yet
        return bars

    intra = [i for i in items if i["pool"] == "intraday" and i["symbol"] in keys]
    if intra:
        try:
            keep, observed, actuals = _intraday(day, intra, bars_for)
            saved = {(r["source"], r["ref"]) for r in query(
                f"SELECT DISTINCT source, ref FROM {TABLE} WHERE made_on = DATE'{day}' AND unit = '5m'")}
            new = [i for i in keep if (i["source"], i["ref"]) not in saved]  # the live job made the rest
            if new:
                ks = {i["k"] for i in new}
                query(intraday_sql(day, new, [o for o in observed if o[0] in ks], [a for a in actuals if a[0] in ks]),
                      max_wait=900)
            ref = {i["k"]: (i["source"], i["ref"]) for i in keep if (i["source"], i["ref"]) in saved}
            fills = [(*ref[k], s, price) for k, s, _, price in actuals if k in ref]
            if fills:
                query(fill_sql(day, fills))
            done["intraday"] = len(keep)
        except Exception as err:  # noqa: BLE001 - the daily forecasts still run
            print(f"intraday forecasts failed: {err}")
            done["failed"].append("intraday")
    daily = [i for i in items if i["pool"] in STEPS]
    newest = query("SELECT max(day) AS day FROM upx.silver.nse_eq_daily")
    if daily and not (newest and str(newest[0]["day"]) == str(day)):
        print(f"no close for {day} yet (newest {newest[0]['day'] if newest else None}); daily forecasts skipped")
    elif daily:  # only on a trading day with today's close
        try:
            query(clear_sql(day, "day"))
            query(daily_sql(day, daily), max_wait=900)
            done["daily"] = len(daily)
        except Exception as err:  # noqa: BLE001 - keep the view and the app export going
            print(f"daily forecasts failed: {err}")
            done["failed"].append("daily")
    query(VIEW_SQL)
    return done


if __name__ == "__main__":
    from lakehouse import guard
    _store, _day = storage.S3(os.environ["UPX_STATE_BUCKET"]), datetime.now(IST).date()
    if guard.stopped(_store, _day.isoformat()):
        print(json.dumps({"skipped": "Databricks stopped for today"}))
    else:
        print(json.dumps(run(_day, _store)))

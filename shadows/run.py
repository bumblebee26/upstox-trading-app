"""The daily intraday shadow job (16:10 IST, after the close): every variant in the catalog on today's
1-minute candles of the liquid Nifty 500, with Upstox charges. Results go to the state bucket under
shadows/intraday/<day>.json. A01 and A02 replay the AI's real entries of the day (from its journal) with the
rule exits X1 and X3, to show whether the AI's exits add value. shadows/daily.py runs next.

  python -m shadows.run
"""
import json
import logging
import re
import tempfile
from datetime import datetime, timedelta, timezone

from core import costs, journal, storage, upstox
from shadows import daytype
from shadows import intraday as si
from shadows import sim
from trader import exits, messages, risk, telegram, universe

log = logging.getLogger("upx")
IST = timezone(timedelta(hours=5, minutes=30))
MIN_TURNOVER_CR, MIN_PRICE = 50.0, 50.0


AI_SPLITS = {"A01": "X1", "A02": "X3"}
CHOICE_DAYS = 40  # about two months of shadow days for the weekly exit choice


def weekly_exit_choice(store, day):
    """Each Friday after the shadows: which live exit (X3, X4, X5, X7, X10) each core setup uses next week, from the last
    CHOICE_DAYS shadow days (best average R with 30+ trades, else X4). The live engine reads it at start_day."""
    # Only days whose core shadows used the live stop floor (from 28 Dec): before that they tested the setups' narrow
    # stops, which picked X5 for trades the live pool ran on far wider stops (24 Dec review).
    keys = sorted(k for k in store.list("shadows/intraday/") if k.endswith(".json"))[-CHOICE_DAYS:]
    days = [d for d in (storage.get_json(k, store=store) or {} for k in keys) if d.get("stop_floor")]
    out = {"as_of": day, "days": len(days), "choice": exits.choose(days)}
    storage.put_json(exits.CHOICE_KEY, out, store=store)
    return out


def market_closed(now, ux):
    day = now.date().isoformat()
    return now.weekday() >= 5 or any(h.get("date") == day and h.get("holiday_type") == "TRADING_HOLIDAY"
                                     and "NSE" in (h.get("closed_exchanges") or []) for h in ux.holidays())


def ai_entries(day, store):
    """The AI's filled intraday entries of `day` as signals: the next minute's open after the real fill, the
    stop it reviewed."""
    local = tempfile.mkdtemp()
    journal.restore(day, base_dir=local, mirror=store)
    events = journal.read(day, base_dir=local)
    reviews = {e["review_id"]: e for e in events if e["event"] == "review"}
    floors = {e["review_id"]: e["stop"] for e in events if e["event"] == "stop_floor"}  # the stop the trade really had
    out = []
    for f in events:
        r = reviews.get(f.get("review_id"))
        if f["event"] != "fill" or not r or not f.get("at"):
            continue
        start = datetime.fromisoformat(f["at"]).replace(second=0) + timedelta(minutes=1)
        out.append(sim.Signal(r["symbol"], r["key"], r["side"], start.isoformat()[:16],
                              float(floors.get(f["review_id"], r["stop"]))))
    return out


def replay_reviews(events, candles, ids):
    """What each reviewed AI trade in `ids` does when replayed the same way: from the minute after the review, with its own
    stop and target, to the 15:15 square-off (no slippage on a target, as for every shadow). A signal (from 14 Dec)
    is replayed with its own exit rule and, from 28 Dec, the stop the live trade would have had (the cost floor), so a
    veto is judged against the trade the code would really have run; an older review with its target (X1).
    r is the result in multiples of the risk after Upstox's charges, sized as the live pool sizes (24 Dec review);
    r_before_costs is the same trade before them."""
    floors = {e.get("review_id"): float(e["stop"]) for e in events if e["event"] == "stop_floor"}
    live = risk.POOLS["intraday"]
    risk_rs = live["capital"] * live["risk_pct"] / 100
    margin = live["capital"] * live["max_position_pct"] / 100 * live["leverage"]
    out = []
    for r in (e for e in events if e["event"] == "review" and e["review_id"] in ids):
        start = datetime.fromisoformat(r["at"]).replace(second=0) + timedelta(minutes=1)
        rule = r.get("exit_rule") or "X1"
        target = float(r["target"]) if r.get("target") is not None and rule == "X1" else None
        stop = float(r["stop"])
        if r.get("exit_rule"):  # a signal: the stop the live pool would have used
            stop = floors.get(r["review_id"]) or sim.floor_stop(float(r.get("entry") or stop), stop, r["side"])
        sig = sim.Signal(r["symbol"], r["key"], r["side"], start.isoformat()[:16], stop, target)
        one = candles.get(r["key"]) or []
        vwap = None
        if rule == "X7" and one:
            ctx = si.build_context(r["symbol"], r["key"], one, [])
            vwap = {e[11:16]: v for e, v in zip(ctx.end, ctx.vwap)}
        t = sim.simulate_trade(sig, one, rule, vwap)
        if t is None:
            continue
        sign = 1 if r["side"] == "BUY" else -1
        qty = max(1, int(min(risk_rs / t["risk_per_share"], margin / t["entry"])))
        paid = costs.intraday_estimate(qty, r["side"], t["entry"]) + \
            costs.intraday_estimate(qty, "SELL" if r["side"] == "BUY" else "BUY", t["exit"])
        move = sign * (t["exit"] - t["entry"])
        out.append({"symbol": r["symbol"], "review_id": r["review_id"], "setup": r.get("setup"), "exit_rule": rule,
                    "stop": stop,
                    "council_yes_pct": (r.get("council") or {}).get("yes_pct"), "take_from_pct": r.get("take_from_pct"),
                    "exit_reason": t["exit_reason"], "reached_target": t["exit_reason"] == "target",
                    "r": round((move * qty - paid) / (t["risk_per_share"] * qty), 2),
                    "r_before_costs": round(move / t["risk_per_share"], 2)})
    return out


# A veto that names a limit of the risk gate (cool-off, open positions, one per sector, trades a day) isn't the AI's
# judgement of the trade. shortcut: read from its words, checked on the vetoes of 22-24 Dec; one that also names a
# real reason is marked too. Upgrade: a reason code from the AI.
GATE_VETO = re.compile(r"\bgate\b|cool-?off|positions? (already )?open|daily[- ]loss|day limit|per sector|tradable list", re.I)


def _filled(events):
    return {e.get("review_id") for e in events if e["event"] == "fill"}


def skipped_outcomes(events, candles):
    """What each reviewed-but-never-filled signal would have done, and why it wasn't taken: vetoed by the AI, or
    blocked by the risk gate (kept apart, since the AI didn't reject those)."""
    why = {e.get("review_id"): e.get("why") for e in events if e["event"] == "skipped"}
    vetoed = {e.get("review_id") for e in events if e["event"] == "skipped" and e.get("veto")}
    blocked = {e.get("review_id") or e.get("signal_id"): e.get("reason") for e in events
               if e["event"] == "blocked_by_risk_gate"}
    ids = {e["review_id"] for e in events if e["event"] == "review"} - _filled(events)
    return [dict(o, vetoed=o["review_id"] in vetoed, why=why.get(o["review_id"]), blocked=blocked.get(o["review_id"]),
                 gate_veto=o["review_id"] in vetoed and bool(GATE_VETO.search(str(why.get(o["review_id"])))))
            for o in replay_reviews(events, candles, ids)]


def taken_outcomes(events, candles):
    """The trades the AI took, replayed exactly like the ones it vetoed (25 Dec: January's test of whether its choices
    add value), beside what each really made: the real fill comes later and may be closed early."""
    fills = {e["review_id"]: e for e in events if e["event"] == "fill"}
    out = []
    for o in replay_reviews(events, candles, _filled(events)):
        f = fills[o["review_id"]]
        exits = [e for e in events if e["event"] == "exit" and e.get("review_id") == o["review_id"]]
        net = round(sum(float(e["net_rs"]) for e in exits), 2) if exits else None
        risk_rs = abs(float(f["price"]) - o["stop"]) * float(f["qty"])
        out.append(dict(o, real_net_rs=net, real_exit=exits[-1].get("reason") if exits else None,
                        real_r=round(net / risk_rs, 2) if exits and risk_rs else None))
    return out


def outcome_line(o):
    if o.get("council_yes_pct") is not None:  # a council review (before 14 Dec)
        return (f"{o['symbol']} ({o.get('setup') or 'no setup'}): council {o['council_yes_pct']}% vs "
                f"{o.get('take_from_pct')}% needed; had it been taken: {o['exit_reason']}, {o['r']:+.2f}R")
    head = f"vetoed ({o['why']})" if o.get("vetoed") else "not taken"
    return (f"{o['symbol']} ({o.get('setup') or 'no setup'}, exit {o.get('exit_rule')}): {head}; "
            f"had it been taken: {o['exit_reason']}, {o['r']:+.2f}R")


def run_day(now=None, store=None, ux=upstox, tg=telegram, members=None, charges=costs.order):
    now = now or datetime.now(IST).replace(tzinfo=None)
    day = now.date()
    if market_closed(now, ux):
        return {"skipped": "no trading today"}
    store = store or storage.backend()
    members = universe.nifty500(store=store) if members is None else members
    ins = ux.instruments()
    start, yesterday = day - timedelta(days=400), day - timedelta(days=1)

    def history(key):
        try:
            return [d for d in ux.historical_candles(key, "days", 1, start, yesterday) if d["ts"][:10] < day.isoformat()]
        except (RuntimeError, upstox.UpstoxError) as err:
            log.warning("daily candles for %s failed: %s", key, err)
            return []

    def today_1m(key):
        try:
            return ux.intraday_candles(key, 1)
        except (RuntimeError, upstox.UpstoxError) as err:
            log.warning("1-minute candles for %s failed: %s", key, err)
            return []

    # The universe: yesterday's guardrails (price, average turnover), as for the live screen.
    daily, liquid = {}, []
    for sym in members:
        info = ins["eq"].get(sym)
        if not info:
            continue
        d = history(info["key"])
        base = universe.baseline_row(d)
        if base and base["avg_turnover_cr"] >= MIN_TURNOVER_CR and base["prev_close"] >= MIN_PRICE:
            daily[sym], liquid = d, liquid + [sym]

    idx = ins["index"]
    nifty_daily = history(idx["Nifty 50"]) if "Nifty 50" in idx else []
    closes = [d["close"] for d in nifty_daily]
    ema200 = (sum(closes[-200:]) / 200) if len(closes) >= 200 else None  # shortcut: a simple 200-day average
    above = closes[-1] > ema200 if ema200 else None
    vix_daily = history(idx["India VIX"]) if "India VIX" in idx else []
    vix_prev = vix_daily[-1]["close"] if vix_daily else None
    nifty_one = today_1m(idx["Nifty 50"]) if "Nifty 50" in idx else []
    first = min(nifty_one, key=lambda c: c["ts"]) if nifty_one else None
    kind = daytype.day_type(closes, first and first["open"], [d["close"] for d in vix_daily])  # facts known at 09:15
    sector_one = {}
    contexts, candles = [], {}
    for sym in liquid:
        key = ins["eq"][sym]["key"]
        one = today_1m(key)
        if not one:
            continue
        sector = universe.sector_index((members.get(sym) or {}).get("industry"))
        if sector not in sector_one:
            sector_one[sector] = today_1m(idx[sector]) if sector in idx else []
        c = si.build_context(sym, key, one, daily[sym], nifty_one=nifty_one, sector_one=sector_one[sector],
                             vix_prev=vix_prev, nifty_above_200=above)
        contexts.append(c)
        candles[key] = one
    five_vwap = {c.key: {e[11:16]: v for e, v in zip(c.end, c.vwap)} for c in contexts}

    priced = {}

    def charge(key, qty, side, price):  # the same order in several variants is priced once
        k = (key, qty, side, price)
        if k not in priced:
            priced[k] = charges(key, qty, "intraday", side, price)
        return priced[k]

    results, total, found = {}, 0, {}
    for name, (rule, exit_rule, overlay) in si.VARIANTS.items():
        if (rule, overlay) not in found:  # exit variants share their entry's signals
            found[(rule, overlay)] = [s for c in contexts for s in si.signals(c, rule, overlay, floor=rule in si.CORE_RULES)]
        sigs = found[(rule, overlay)]
        trades = sim.run_day(sigs, candles, exit_rule, charge, five_vwap)
        results[name] = {"trades": trades, "net_rs": round(sum(t["net_rs"] for t in trades), 2),
                         "wins": sum(1 for t in trades if t["net_rs"] > 0)}
        total += len(trades)
    ai = ai_entries(day.isoformat(), store)
    local = tempfile.mkdtemp()
    journal.restore(day.isoformat(), base_dir=local, mirror=store)
    events = journal.read(day.isoformat(), base_dir=local)
    keys = {s.key for s in ai} | {e["key"] for e in events if e["event"] == "review" and e.get("key")}
    for key in keys:
        if key not in candles:  # the AI may trade or review a stock outside the shadows' universe
            candles[key] = today_1m(key)
    skipped = skipped_outcomes(events, candles)
    for o in skipped:  # in the journal, so the lakehouse's review log shows what each skip would have done
        journal.append(day.isoformat(), "skip_outcome", base_dir=local, mirror=store,
                       event_id=f"{o['review_id']}-outcome", **o)
        print("skipped review:", outcome_line(o))
    taken = taken_outcomes(events, candles)
    for o in taken:  # its own event: skip_outcome feeds the lessons and the review log as "had it been taken"
        journal.append(day.isoformat(), "taken_outcome", base_dir=local, mirror=store,
                       event_id=f"{o['review_id']}-taken-outcome", **o)
        print(f"taken trade: {o['symbol']} replayed {o['r']:+.2f}R, real {o['real_r']}R")
    for name, exit_rule in AI_SPLITS.items():
        trades = sim.run_day(ai, candles, exit_rule, charge, five_vwap)
        results[name] = {"trades": trades, "net_rs": round(sum(t["net_rs"] for t in trades), 2),
                         "wins": sum(1 for t in trades if t["net_rs"] > 0)}
        total += len(trades)
    storage.put_json(f"shadows/intraday/{day.isoformat()}.json",
                     {"day": day.isoformat(), "universe": liquid, "vix_prev": vix_prev, "nifty_above_200": above,
                      "stop_floor": True, "day_type": kind, "expiry": daytype.expiry(day), "variants": results, "skipped_reviews": skipped,
                      "taken_reviews": taken}, store=store)
    ranked = sorted(results.items(), key=lambda kv: -kv[1]["net_rs"])
    traded = [(n, r) for n, r in ranked if r["trades"]]
    lines = [f"🧪 Shadows · {day.day} {day:%b} · {len(results)} variants · {total} paper trades · {len(liquid)} stocks",
             f"Day type: {kind or 'unknown (too little history)'}{' · weekly expiry' if daytype.expiry(day) else ''}"]
    if traded:
        best, worst = traded[0], traded[-1]
        lines.append(f"Best {best[0]} {messages.inr(best[1]['net_rs'], sign=True)} · "
                     f"worst {worst[0]} {messages.inr(worst[1]['net_rs'], sign=True)} (one day says little)")
    if skipped:
        lines += ["Skipped reviews:"] + [outcome_line(o) for o in skipped]
    if day.weekday() == 4:  # Friday: next week's exit for each setup of the live pool
        choice = weekly_exit_choice(store, day.isoformat())["choice"]
        lines.append("Next week's exits: " + " · ".join(f"{e} {x}" for e, x in choice.items()))
    tg.send("\n".join(lines))
    return {"trades": total, "variants": len(results), "universe": len(liquid)}


if __name__ == "__main__":
    print(json.dumps(run_day()))

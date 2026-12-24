"""Backtests (B2): every intraday shadow rule on the minute history, train 2022-24, check 2025-26.

  python -m backtest.run year 2023     one year: every rule on every liquid Nifty 500 stock-day, booked under the
                                       shadows' own limits; saved to backtest/results/<year>.json.gz
  python -m backtest.run report        train and check numbers for every rule (all trades, and only those the
                                       real pool's cost gate would take, also at 1.5x charges), and the backtest
                                       against the paper shadows on the days both cover; backtest/report.json and Markdown
                                       tables on stdout
Run from Actions > Backtest once the backfill is done (one job per year, then the report).

The same code as the daily shadows (shadows/intraday.py for contexts and signals, shadows/sim.py for fills, exits
and the day's limits), so nothing new has to be trusted. Differences, all on the cautious side or stated:
  charges     Upstox's intraday formula worked out offline (core/costs.intraday_estimate)
  universe    today's Nifty 500 members (survivorship bias: stocks that left since 2022 are missing)
  context     each day sees only daily candles before it; the AI split rules (A01, A02) are left out (no AI then)
Needs UPX_STATE_BUCKET (the history/ files from backtest/backfill.py).
"""
import bisect
import gzip
import json
import os
import sys
from datetime import date

from backtest import backfill as bf
from core import costs, storage
from shadows import daytype
from shadows import intraday as si
from shadows import sim
from shadows.run import MIN_PRICE, MIN_TURNOVER_CR
from trader import universe

VARIANTS = si.VARIANTS
TRAIN_TO = "2024-12-31"
MIN_TRADES = 30  # in each period, before a rule can be said to hold up
# Review 2 (24 Dec): the bar before the AI may pick a rule by day type: in both periods 200 trades over 40 days of the
# type, an average of +0.2R after costs in the check period (above 0 in train), and a positive net over its latest 20.
BAR_TRADES, BAR_DAYS, BAR_R, RECENT_DAYS = 200, 40, 0.2, 20


def period(day):
    return "train" if day <= TRAIN_TO else "check"


def _rows(packed_days, day):
    return [{"ts": f"{day}T{r[0]}:00+05:30", "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]}
            for r in packed_days.get(day) or []]


def _daily(store, name):
    body = store.get(f"history/daily/{name}.json.gz")
    days = bf.unpack(body)["days"] if body else {}
    rows = [r for d in sorted(days) for r in _rows(days, d)]
    return [r["ts"][:10] for r in rows], rows


def _charge(key, qty, side, price):
    return costs.intraday_estimate(qty, side, price)


def run_year(year, store, members=None):
    """Every rule on every liquid stock-day of `year`; saves {variant: {day: {n, wins, net, r}}}."""
    members = members if members is not None else universe.parse_members(
        (store.get("universe/nifty500.csv") or b"").decode("utf-8"))
    names = sorted(k.rsplit("/", 1)[1][:-8] for k in store.list(f"history/minutes/{year}/"))
    index_days = {n[1:]: bf.unpack(store.get(f"history/minutes/{year}/{n}.json.gz"))["days"] for n in names if n.startswith("_")}
    nifty_dates, nifty_daily = _daily(store, "_Nifty 50")
    vix_dates, vix_daily = _daily(store, "_India VIX")
    types = {}  # each day's type, from facts known at 09:15 (shadows/daytype.py), as the live shadows record it
    for day, rows in (index_days.get("Nifty 50") or {}).items():
        one = _rows({day: rows}, day)
        n_past, v_past = bisect.bisect_left(nifty_dates, day), bisect.bisect_left(vix_dates, day)
        types[day] = {"type": daytype.day_type([r["close"] for r in nifty_daily[max(0, n_past - 40):n_past]],
                                               min(one, key=lambda c: c["ts"])["open"] if one else None,
                                               [r["close"] for r in vix_daily[max(0, v_past - 40):v_past]]),
                      "expiry": daytype.expiry(date.fromisoformat(day))}
    store.put(f"backtest/daytypes/{year}.json", json.dumps(types, sort_keys=True).encode())
    groups = {}
    for name, (rule, exit_rule, overlay) in VARIANTS.items():
        groups.setdefault((rule, overlay), []).append((name, exit_rule))
    cands = {v: {} for v in VARIANTS}  # variant -> day -> [(signal, trade)]
    stock_days = 0
    for sym in (n for n in names if not n.startswith("_")):
        days = bf.unpack(store.get(f"history/minutes/{year}/{sym}.json.gz"))["days"]
        dates, daily = _daily(store, sym)
        sector = universe.sector_index((members.get(sym) or {}).get("industry"))
        for day in sorted(days):
            past = daily[max(0, bisect.bisect_left(dates, day) - 400):bisect.bisect_left(dates, day)]
            base = universe.baseline_row(past)
            if not base or base["avg_turnover_cr"] < MIN_TURNOVER_CR or base["prev_close"] < MIN_PRICE:
                continue  # yesterday's guardrails, as for the live screen
            one = _rows(days, day)
            n_past = bisect.bisect_left(nifty_dates, day)
            closes = [r["close"] for r in nifty_daily[max(0, n_past - 200):n_past]]
            above = closes[-1] > sum(closes) / 200 if len(closes) >= 200 else None
            v_past = bisect.bisect_left(vix_dates, day)
            c = si.build_context(sym, sym, one, past, nifty_one=_rows(index_days.get("Nifty 50", {}), day),
                                 sector_one=_rows(index_days.get(sector, {}), day),
                                 vix_prev=vix_daily[v_past - 1]["close"] if v_past else None, nifty_above_200=above)
            stock_days += 1
            five = {e[11:16]: v for e, v in zip(c.end, c.vwap)}
            for (rule, overlay), named in groups.items():
                for sig in si.signals(c, rule, overlay, floor=rule in si.CORE_RULES):
                    for name, exit_rule in named:
                        cands[name].setdefault(day, []).append((sig, sim.simulate_trade(sig, one, exit_rule, five)))
    results = {}
    for name, by_day in cands.items():
        results[name] = {}
        for day, cs in sorted(by_day.items()):
            trades = sim.book(cs, _charge)
            if trades:
                results[name][day] = {"n": len(trades), "wins": sum(1 for t in trades if t["net_rs"] > 0),
                                      "net": round(sum(t["net_rs"] for t in trades), 2), "r": [t["r"] for t in trades],
                                      # per trade: would the real cost gate take it, its net, charges (₹ and in R)
                                      "g": [t["gate_ok"] for t in trades], "nets": [t["net_rs"] for t in trades],
                                      "ch": [t["charges_rs"] for t in trades],
                                      "cr": [round(t["charges_rs"] / (t["risk_per_share"] * t["qty"]), 3) for t in trades]}
    store.put(f"backtest/results/{year}.json.gz", gzip.compress(json.dumps(results, separators=(",", ":")).encode()))
    return {"year": year, "stocks": len([n for n in names if not n.startswith("_")]), "stock_days": stock_days,
            "trades": sum(d["n"] for v in results.values() for d in v.values())}


def load_daytypes(store, year):
    body = store.get(f"backtest/daytypes/{year}.json")
    return json.loads(body) if body else {}


def by_day_type(merged, types):
    """For each day type: its days in each period and each rule's results on them (as the real pool's cost gate would
    take its trades), best check average first, and which rules pass the bar (BAR_*)."""
    out = {}
    for kind in daytype.TYPES:
        days_of = {p: sorted(d for d, t in types.items() if t.get("type") == kind and period(d) == p) for p in ("train", "check")}
        rules = []
        for v, days in merged.items():
            g = {p: view({d: days[d] for d in days_of[p] if d in days}, gated=True) for p in ("train", "check")}
            tr, ck = stats(g["train"]), stats(g["check"])
            recent = round(sum(g["check"].get(d, {}).get("net", 0) for d in days_of["check"][-RECENT_DAYS:]), 2)
            passes = (min(len(days_of["train"]), len(days_of["check"])) >= BAR_DAYS
                      and min(tr["trades"], ck["trades"]) >= BAR_TRADES and (tr["avg_r"] or 0) > 0
                      and (ck["avg_r"] or 0) >= BAR_R and recent > 0)
            if tr["trades"] or ck["trades"]:
                rules.append({"variant": v, "train": tr, "check": ck, "recent_net_rs": recent, "passes": passes})
        rules.sort(key=lambda r: -(r["check"]["avg_r"] if r["check"]["avg_r"] is not None else -9))
        out[kind] = {"days": {p: len(days_of[p]) for p in days_of},
                     "expiry_days": sum(1 for d, t in types.items() if t.get("type") == kind and t.get("expiry")),
                     "passing": [r["variant"] for r in rules if r["passes"]], "best": rules[:10]}
    return out


def load_results(store, year):
    body = store.get(f"backtest/results/{year}.json.gz")
    return json.loads(gzip.decompress(body)) if body else {}


def stats(days):
    """Trades, win %, average R, profit factor (on R), net ₹ and the worst drop from a high, over {day: {...}}."""
    rs = [r for d in days.values() for r in d["r"]]
    n, wins = len(rs), sum(d["wins"] for d in days.values())
    gain, loss = sum(r for r in rs if r > 0), -sum(r for r in rs if r < 0)
    run, peak, worst = 0.0, 0.0, 0.0
    for day in sorted(days):
        run += days[day]["net"]
        peak, worst = max(peak, run), min(worst, run - peak)
    return {"trades": n, "win_pct": round(100 * wins / n, 1) if n else None, "avg_r": round(sum(rs) / n, 2) if n else None,
            "profit_factor": round(gain / loss, 2) if loss else None, "net_rs": round(run, 2),
            "worst_drawdown_rs": round(worst, 2)}


def view(days, gated=False, cost_x=1.0):
    """The days as the real pool would see them: only trades its cost gate would take (gated), and/or with
    charges cost_x times higher (a stress test). Days saved before the gate fields existed are returned as they are."""
    out = {}
    for day, d in days.items():
        if "g" not in d:
            out[day] = d
            continue
        keep = [i for i in range(len(d["r"])) if d["g"][i] or not gated]
        nets = [d["nets"][i] - (cost_x - 1) * d["ch"][i] for i in keep]
        if keep:
            out[day] = {"n": len(keep), "wins": sum(1 for x in nets if x > 0), "net": round(sum(nets), 2),
                        "r": [round(d["r"][i] - (cost_x - 1) * d["cr"][i], 3) for i in keep]}
    return out


def holds(train, check):
    """An edge in both periods (average R above 0 and profit factor above 1) on enough trades in each."""
    return all(p["trades"] >= MIN_TRADES and (p["avg_r"] or 0) > 0 and (p["profit_factor"] or 0) > 1 for p in (train, check))


def paper_check(store, years):
    """The backtest against the paper shadows on every day both cover: per rule and day, the trade count and net
    from each. "same" means the same number of trades and nets within ₹5 or 2% (the backtest works charges out
    offline; the paper shadows ask Upstox). A backtest that can't reproduce the paper days can't be trusted."""
    test = {}
    for y in years:
        for v, days in load_results(store, y).items():
            for d, x in days.items():
                test[(v, d)] = x
    paper_days = sorted(k.rsplit("/", 1)[1][:-5] for k in store.list("shadows/intraday/") if k.endswith(".json"))
    covered = sorted(set(paper_days) & {d for _, d in test})
    rows = []
    for day in covered:
        paper = (storage.get_json(f"shadows/intraday/{day}.json", store=store) or {}).get("variants") or {}
        for v in sorted(set(VARIANTS) & (set(paper) | {k for k, d in test if d == day})):
            p, t = paper.get(v) or {}, test.get((v, day)) or {}
            pn, pnet, tn, tnet = len(p.get("trades") or []), p.get("net_rs") or 0.0, t.get("n", 0), t.get("net", 0.0)
            if pn or tn:
                gap = round(abs(pnet - tnet), 2)
                rows.append({"variant": v, "day": day, "paper_n": pn, "paper_net": pnet, "test_n": tn, "test_net": tnet,
                             "net_gap": gap, "same": pn == tn and gap <= max(5.0, 0.02 * abs(pnet))})
    same = sum(r["same"] for r in rows)
    tested = sorted(d for _, d in test)
    return {"days": covered, "rows": rows, "history_to": tested[-1] if tested else None,
            "paper_from": paper_days[0] if paper_days else None,
            "summary": {"variant_days": len(rows), "same": same, "same_pct": round(same / len(rows) * 100, 1) if rows else None}}


def _dm(day):
    return f"{int(day[8:])} {date.fromisoformat(day):%b}"


def paper_note(check):
    """One line on the paper-versus-backtest check; with no shared days, why not and when they come."""
    sm = check["summary"]
    if sm["variant_days"]:
        return f"{sm['same']} of {sm['variant_days']} rule-days match ({sm['same_pct']}%)."
    h, p = check.get("history_to"), check.get("paper_from")
    if h and p and h < p:
        month = date.fromisoformat(p).strftime("%B")
        return (f"no days to compare yet: the minute history ends {_dm(h)} and the paper shadows start {_dm(p)}. "
                f"The first comparison comes after the backfill adds {month} (it adds each month once it has ended).")
    return "no days to compare."


def report(store, years):
    merged = {v: {} for v in VARIANTS}
    for y in years:
        for v, days in load_results(store, y).items():
            merged.setdefault(v, {}).update(days)
    out = {}
    for v, days in merged.items():
        split = {p: {d: x for d, x in days.items() if period(d) == p} for p in ("train", "check")}
        tr, ck = stats(split["train"]), stats(split["check"])
        gtr, gck = stats(view(split["train"], gated=True)), stats(view(split["check"], gated=True))
        sck = stats(view(split["check"], gated=True, cost_x=1.5))
        out[v] = {"train": tr, "check": ck, "holds": holds(tr, ck), "gated": {"train": gtr, "check": gck,
                  "holds": holds(gtr, gck), "check_costs_1_5x": sck,
                  "blocked_pct": round(100 * (1 - gck["trades"] / ck["trades"]), 1) if ck["trades"] else None}}
    check = paper_check(store, years)
    types = {}
    for y in years:
        types.update(load_daytypes(store, y))
    kinds = by_day_type(merged, types)
    store.put("backtest/report.json", json.dumps(dict(out, paper_check=check, by_day_type=kinds), indent=1).encode())
    fmt = lambda x, suf="": "–" if x is None else f"{x}{suf}"  # noqa: E731
    lines = ["| Rule | Train trades | Train win % | Train avg R | Train PF | Check trades | Check win % | Check avg R | "
             "Check PF | Check net ₹ | Holds up |", "|---|" + "---|" * 10]
    for v, r in sorted(out.items(), key=lambda kv: (not kv[1]["holds"], -((kv[1]["check"]["avg_r"]) or -9))):
        t, c = r["train"], r["check"]
        lines.append(f"| {v} | {t['trades']} | {fmt(t['win_pct'])} | {fmt(t['avg_r'])} | {fmt(t['profit_factor'])} | "
                     f"{c['trades']} | {fmt(c['win_pct'])} | {fmt(c['avg_r'])} | {fmt(c['profit_factor'])} | "
                     f"{c['net_rs']:,.0f} | {'yes' if r['holds'] else 'no'} |")
    # council review (2 Dec): the same rules judged only on trades the real pool's cost gate would take
    lines += ["", "**As the real pool would trade them** (only trades whose costs are within 30% of the risk; check period, "
              "and again with charges 1.5 times higher):", "",
              "| Rule | Gate blocks % | Check trades | Check win % | Check avg R | Check PF | Avg R at 1.5× costs | Holds up |",
              "|---|" + "---|" * 7]
    for v, r in sorted(out.items(), key=lambda kv: (not kv[1]["gated"]["holds"], -((kv[1]["gated"]["check"]["avg_r"]) or -9))):
        g = r["gated"]
        c, x = g["check"], g["check_costs_1_5x"]
        lines.append(f"| {v} | {fmt(g['blocked_pct'])} | {c['trades']} | {fmt(c['win_pct'])} | {fmt(c['avg_r'])} | "
                     f"{fmt(c['profit_factor'])} | {fmt(x['avg_r'])} | {'yes' if g['holds'] else 'no'} |")
    lines += ["", f"**By day type** (review 2): the best rule on each type in the check years, and the rules that pass the bar "
              f"({BAR_TRADES} trades over {BAR_DAYS} days of the type in both periods, +{BAR_R}R after costs, positive over "
              f"its latest {RECENT_DAYS} days):", "",
              "| Day type | Days (train / check) | Expiry days | Best rule (check) | Its avg R | Its trades | Rules passing |",
              "|---|" + "---|" * 6]
    for kind, k in kinds.items():
        b = next((r for r in k["best"] if r["check"]["trades"]), None)
        lines.append(f"| {kind} | {k['days']['train']} / {k['days']['check']} | {k['expiry_days']} | "
                     f"{b['variant'] if b else '–'} | {fmt(b['check']['avg_r']) if b else '–'} | "
                     f"{b['check']['trades'] if b else '–'} | {', '.join(k['passing']) or 'none'} |")
    odd = sorted((r for r in check["rows"] if not r["same"]), key=lambda r: -r["net_gap"])[:10]
    lines += ["", f"**Backtest vs paper shadows** ({len(check['days'])} days both cover): " + paper_note(check)]
    if odd:
        lines += ["", "| Rule | Day | Paper trades | Backtest trades | Paper net ₹ | Backtest net ₹ |", "|---|" + "---|" * 5]
        lines += [f"| {r['variant']} | {r['day']} | {r['paper_n']} | {r['test_n']} | {r['paper_net']:,.0f} | {r['test_net']:,.0f} |"
                  for r in odd]
    return out, "\n".join(lines)


if __name__ == "__main__":
    store = storage.S3(os.environ["UPX_STATE_BUCKET"])
    if sys.argv[1] == "year":
        print(json.dumps(run_year(int(sys.argv[2]), store)))
    else:
        out, table = report(store, range(2022, 2027))
        print(f"{sum(1 for r in out.values() if r['holds'])} of {len(out)} rules hold up.\n\n{table}")

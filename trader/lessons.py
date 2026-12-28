"""Every two weeks the trader learns from its own trades (owner, 13 Dec): Claude (Opus) reads the last 14 days of
each real pool and writes up to 5 lessons, each tied to the trades it comes from. The trading session and the pools'
plan read them; a lesson never changes a code limit, a stop or a size.

Guards (owner agreed 13 Dec): a lesson needs at least 5 trades behind it (a stock's repeated vetoes in a day count once); it expires after 6 weeks unless found again;
each is scored on what the trades it stopped would have made, and one that keeps stopping winners is dropped. The
owner can drop one on Telegram (/drop I2).

  python -m trader.lessons            run if due (Saturdays; every 14 days from 26 Dec)
  python -m trader.lessons --force    run now
"""
import json
import logging
import re
import sys
from datetime import date, datetime, timedelta, timezone

from core import journal, storage
from trader import telegram
from trader.claude import run_claude

log = logging.getLogger("upx")
IST = timezone(timedelta(hours=5, minutes=30))
POOLS = {"intraday": "I", "swing": "S", "long_term": "T"}  # not L: on a phone it looks like I (26 Dec)
FIRST_RUN = date(2026, 12, 26)  # two weeks after the 12 Dec reset, so it learns only from the new rules
EVERY_DAYS, WINDOW_DAYS, KEEP_DAYS = 14, 14, 42
MIN_TRADES, MAX_LESSONS = 5, 5
DROP_IF_STOPPED = 3  # a lesson cited in this many vetoes whose trades would have made money overall is dropped


def key(pool):
    return f"lessons/{pool}.json"


def load(pool, store):
    return storage.get_json(key(pool), store=store) or {"pool": pool, "next_id": 1, "lessons": [], "dropped": []}


def active(pool, store, today):
    """The lessons in force today, for the session and the pools' plan."""
    return [{k: x[k] for k in ("id", "setup", "when", "do", "evidence")} for x in load(pool, store)["lessons"]
            if x["expires"] >= today.isoformat()]


def for_setup(lessons, setup):
    """The lessons that apply to a signal of this setup (a lesson without a setup applies to all)."""
    return [x for x in lessons if not x.get("setup") or x["setup"] == setup]


def _r(net, entry, stop, qty):
    risk = abs(entry - stop) * qty if entry is not None and stop is not None and qty else 0
    return round(net / risk, 2) if risk else None


def cases(pool, store, base_dir, days):
    """Every closed trade and every vetoed or skipped one in the given days, small enough for a prompt."""
    events = []
    for d in days:
        name = None if pool == "intraday" else pool
        journal.restore(d, base_dir=base_dir, mirror=store, name=name)
        events += [dict(e, day=d) for e in journal.read(d, base_dir=base_dir, name=name)]
    out = []
    if pool == "intraday":
        reviews = {e["review_id"]: e for e in events if e["event"] == "review"}
        fills = {e["review_id"]: e for e in events if e["event"] == "fill"}
        floors = {e["review_id"]: e["stop"] for e in events if e["event"] == "stop_floor"}  # the stop the trade really had
        # Only replays on that stop and after charges (they carry r_before_costs, from 25 Dec) can be compared.
        outcome = {e["review_id"]: e.get("r") for e in events if e["event"] == "skip_outcome" and "r_before_costs" in e}
        for e in events:
            rid = e.get("review_id")
            r = reviews.get(rid, {})
            base = {"id": rid, "day": e["day"], "symbol": e.get("symbol"), "setup": r.get("setup"),
                    "side": r.get("side"), "at": (r.get("at") or "")[11:16], "exit_rule": r.get("exit_rule"),
                    "watch_reason": r.get("watch_reason")}
            if e["event"] == "exit" and rid in fills:
                f = fills[rid]
                out.append(dict(base, kind="trade", reason=e.get("reason"), net_rs=e.get("net_rs"),
                                r=_r(e.get("net_rs") or 0, f.get("price"), floors.get(rid, r.get("stop")), f.get("qty")),
                                why=f.get("why")))
            elif e["event"] == "skipped":
                out.append(dict(base, kind="veto" if e.get("veto") else "skipped", fact=e.get("why"),
                                would_have_r=outcome.get(rid)))
        return out
    fills = {}
    for e in events:
        if e["event"] == "fill":
            fills[e["symbol"]] = e
        elif e["event"] == "exit":
            f = fills.pop(e["symbol"], None) or {}
            out.append({"id": f"{pool}-{e['symbol']}-{e['day']}", "day": e["day"], "symbol": e["symbol"],
                        "kind": "trade", "bought": f.get("day"), "reason": e.get("reason"), "net_rs": e.get("net_rs"),
                        "r": _r(e.get("net_rs") or 0, f.get("price"), f.get("stop"), f.get("qty")),
                        "fundamental": f.get("fundamental"), "news": f.get("news"), "why": f.get("why")})
    return out


def once(case_list):
    """Only the first veto or skip per stock and side each day: a refused stock signals again every few minutes, but it
    could have been traded once (28 Dec: 86 vetoes came from 12 stocks). Closed trades all stay."""
    seen, out = set(), []
    for c in case_list:
        mark = (c["day"], c.get("symbol"), c.get("side"))
        if c["kind"] != "trade":
            if mark in seen:
                continue
            seen.add(mark)
        out.append(c)
    return out


def with_result(case_list):
    """Closed trades, and the first veto or skip of each stock whose replay is known: the others prove nothing."""
    return once([c for c in case_list if c["kind"] == "trade" or c.get("would_have_r") is not None])


_ASK = """You review a PAPER {pool} stock pool on NSE (dummy money). Below are its last two weeks: closed trades
(r = result in multiples of the risk) and, for intraday, signals it vetoed or skipped with what they would have done
(would_have_r). Find repeated mistakes: losses that share a condition, or vetoes that kept stopping winners.
Give at most {n} lessons as one JSON object and nothing else:
{{"lessons": [{{"setup": "<a setup name, or null for all>", "when": "<the condition, in terms the tools return>",
"do": "<veto, demand more, size nothing different, or exit earlier: one sentence>", "trades": ["<case id>", ...]}}]}}
Each lesson must list at least {m} case ids that show it. A clock time alone is never a reason to veto (entry times are
tested separately): name what the market or the stock was doing. No lesson is better than a weak one.
CASES: {cases}
LESSONS IN FORCE (keep one only if the cases still show it; same wording keeps its id): {old}"""


def ask(pool, case_list, old, runner=run_claude):
    text = runner(_ASK.format(pool=pool, n=MAX_LESSONS, m=MIN_TRADES, cases=json.dumps(case_list, default=str),
                              old=json.dumps(old)), 300, "opus")
    m = re.search(r"\{.*\}", text or "", re.S)
    got = json.loads(m.group(0)) if m else {}
    return got.get("lessons") or [] if isinstance(got, dict) else []


def score(lesson, case_list):
    """Vetoes that cite the lesson's id (a stock's first each day), and what those trades would have made (in R)."""
    cited = once([c for c in case_list if c.get("kind") == "veto" and re.search(rf"\b{lesson['id']}\b", c.get("fact") or "")])
    rs = [c["would_have_r"] for c in cited if c.get("would_have_r") is not None]
    return {"vetoes": len(cited), "would_have_r": round(sum(rs), 2)}


_CLOCK_WORDS = set("a after am and at before between buy either entry from in is ist later long or sell short side signal than "
                   "the time to until when".split())


def clock_only(when):
    """True when a condition names only a clock time (and perhaps a side), nothing about the market or the stock."""
    text, times = re.subn(r"\d{1,2}:\d{2}", " ", when.lower())
    return times > 0 and not set(re.findall(r"[a-z0-9]+", text)) - _CLOCK_WORDS


def update(state, proposed, case_list, today):
    """Merge Claude's lessons into the saved ones. Returns (state, notes)."""
    ids = {c["id"] for c in with_result(case_list)}
    notes, keep = [], []
    for x in state["lessons"]:
        x["score"] = score(x, case_list)
        if x["score"]["vetoes"] >= DROP_IF_STOPPED and x["score"]["would_have_r"] > 0:
            notes.append(f"dropped {x['id']}: its vetoes would have made {x['score']['would_have_r']:+}R")
        elif x["expires"] < today.isoformat():
            notes.append(f"expired {x['id']}")
        else:
            keep.append(x)
    by_when = {x["when"].strip().lower(): x for x in keep}
    for p in proposed[:MAX_LESSONS]:
        trades = [t for t in p.get("trades") or [] if t in ids]
        when, do = str(p.get("when") or "").strip(), str(p.get("do") or "").strip()
        if len(set(trades)) < MIN_TRADES or not when or not do:
            notes.append(f"not kept (fewer than {MIN_TRADES} trades): {when[:60]}")
            continue
        if do.lower().startswith("veto") and clock_only(when):
            notes.append(f"not kept (a veto on clock time alone): {when[:60]}")
            continue
        rs = [c["r"] for c in case_list if c["id"] in trades and c.get("r") is not None]
        evidence = {"trades": sorted(set(trades)), "n": len(set(trades)),
                    "avg_r": round(sum(rs) / len(rs), 2) if rs else None}
        same = by_when.get(when.lower())
        if same:  # found again: renewed
            same.update(do=do, evidence=evidence, expires=(today + timedelta(days=KEEP_DAYS)).isoformat())
            continue
        lid = f"{POOLS[state['pool']]}{state['next_id']}"
        state["next_id"] += 1
        new = {"id": lid, "setup": p.get("setup") or None, "when": when[:300], "do": do[:200], "evidence": evidence,
               "since": today.isoformat(), "expires": (today + timedelta(days=KEEP_DAYS)).isoformat()}
        keep.append(new)
        by_when[when.lower()] = new
    state["lessons"] = keep
    state["last_run"] = today.isoformat()
    return state, notes


def due(today, last_run):
    if today < FIRST_RUN or today.weekday() != 5:
        return False
    return last_run is None or (today - date.fromisoformat(last_run)).days >= EVERY_DAYS - 1


def drop(pool_or_id, store):
    """/drop I2 from Telegram: the owner removes a lesson."""
    lid = re.sub(r"^L", "I", pool_or_id.upper())  # a small L typed for a capital I
    pool = next((p for p, letter in POOLS.items() if lid.startswith(letter)), None)
    if not pool:
        return f"No lesson {lid}."
    st = load(pool, store)
    hit = [x for x in st["lessons"] if x["id"] == lid]
    if not hit:
        return f"No lesson {lid}."
    st["lessons"] = [x for x in st["lessons"] if x["id"] != lid]
    st["dropped"].append(dict(hit[0], dropped_by="owner"))
    storage.put_json(key(pool), st, store=store)
    return f"Dropped {lid}: {hit[0]['when']}"


def listing(store, today):
    lines = []
    for pool in POOLS:
        for x in active(pool, store, today):
            lines.append(f"{x['id']} ({pool}{', ' + x['setup'] if x.get('setup') else ''}): when {x['when']} → "
                         f"{x['do']} ({x['evidence']['n']} trades, avg {x['evidence']['avg_r']}R). Remove: /drop_{x['id']}")
    return "\n".join(["📚 Lessons in force"] + lines) if lines else "📚 No lessons in force."


def run(store=None, base_dir=None, today=None, runner=run_claude, tg=telegram, force=False):
    store = store or storage.backend()
    today = today or datetime.now(IST).date()
    if not force and not due(today, load("intraday", store).get("last_run")):
        return {"skipped": "not due"}
    days = [(today - timedelta(days=i)).isoformat() for i in range(WINDOW_DAYS, 0, -1)]
    out, msg = {}, [f"📚 Lessons · {today:%-d %b} (last {WINDOW_DAYS} days)"]
    for pool in POOLS:
        st = load(pool, store)
        cs = cases(pool, store, base_dir, days)
        known = with_result(cs)
        proposed = ask(pool, known, active(pool, store, today), runner=runner) if known else []
        st, notes = update(st, proposed, cs, today)
        storage.put_json(key(pool), st, store=store)
        out[pool] = {"cases": len(cs), "lessons": [x["id"] for x in st["lessons"]], "notes": notes}
        msg += [f"{pool}: {len(cs)} cases, {len(known)} counted"] + [f"  {x['id']}: when {x['when']} → {x['do']}" for x in st["lessons"]] + \
               [f"  ({n})" for n in notes]
    tg.send("\n".join(msg + ["/lessons lists them, each with a link that removes it."]))
    return out


if __name__ == "__main__":
    print(json.dumps(run(force="--force" in sys.argv), default=str)[:3000])

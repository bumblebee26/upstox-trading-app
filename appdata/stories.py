"""Stories for the app's logo ring (dummy-money paper trader): Claude tells the day's story from the data.

  morning    08:45 IST weekdays, after the 08:40 brief: the brief, market rates that moved, the watchlist
  evening    17:10 IST weekdays, after the 16:55 app update: the day's trades, the pools and the best shadow
  reviews    Saturday 11:00 IST: the weekly review, plus the monthly one after a month ends and the quarterly
             one after a quarter ends (both on the first Saturday of the month)

Claude chooses what is worth telling and writes each story as slides: a headline, one or two sentences and a
picture type the app draws (big number, bars, before and after, a short list, the VIX mood). Before saving:
a slide whose shape is wrong, that quotes a number not in the data, or that tells the reader what to buy or
sell is dropped. If Claude fails, plain-data stories are saved instead. Daily stories last until midnight;
each review stays until the next one of its kind.

Usage: python -m appdata.stories morning|evening|reviews   (needs UPX_STATE_BUCKET, UPX_APP_BUCKET)
"""

import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone

from core import storage
from trader.council import run_claude

IST = timezone(timedelta(hours=5, minutes=30))
DESK, LIVE, STORIES = "app/data/desk.json", "app/data/live.json", "app/data/stories.json"
MODELS = {"morning": "sonnet", "evening": "sonnet", "weekly": "sonnet", "monthly": "opus", "quarterly": "opus"}
VISUALS = {"big", "bars", "compare", "list", "mood", "none"}
ADVICE = re.compile(r"\b(you should|you could|consider (buying|selling)|time to (buy|sell)|good time to|we recommend|"
                    r"recommend(ed)? (buying|selling)|worth buying|must (buy|sell)|(buy|sell) now|load up|book profits?)\b", re.I)
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")

PROMPT = """You write short Instagram-style stories for a paper-trading app (dummy money, NSE India). The owner
opens them on his phone. Tell the story behind the numbers: what moved, why it matters, what changed since
yesterday or last period. Judge what is worth telling; leave out anything ordinary (a rate that barely moved,
a quiet index). Plain English, IST times, ₹ amounts written in full (₹1,28,450, not "1.28 lakh"), dates like
"4 Dec".

Rules:
- Use only numbers that appear in the data below (you may round them). Never work out new numbers.
- Describe; never advise. No "buy", "sell", "consider", "should" aimed at the reader. It is paper money.
- {count} stories, each 1-5 slides. Each slide: "headline" (max 8 words), "text" (1-2 sentences, max 220 chars),
  "mood" (up, down, calm or alert) and "visual", one of:
    {{"type": "big", "label": str, "value": n, "unit": "₹"|"%"|"points"|"", "delta_pct": n}}
    {{"type": "bars", "unit": "%"|"₹", "items": [{{"label": str, "value": n}}, ...up to 6]}}
    {{"type": "compare", "unit": str, "before": {{"label": str, "value": n}}, "after": {{"label": str, "value": n}}}}
    {{"type": "list", "items": [{{"label": str, "value": str, "dir": "up"|"down"|"flat"}}, ...up to 5]}}
    {{"type": "mood", "level": "calm"|"normal"|"nervous"|"fearful", "value": n}}
    {{"type": "none"}}
- Each story: "id" (short slug), "title" (max 4 words, shown under the ring), "emoji" (one), "slides".

This is the {what}. Data (JSON):
{data}

Answer with JSON only: {{"stories": [...]}}"""

WHAT = {"morning": "morning stories, before the market opens (the brief, rates and indices that moved, the watchlist)",
        "evening": "evening stories, after the market closed (today's trades and result per pool, holdings, the best shadow)",
        "weekly": "weekly review ({start} to {end}): money made or lost per pool, best and worst trades, what worked",
        "monthly": "monthly review ({start} to {end}): the month per pool, setups that worked, how the AI's calls did",
        "quarterly": "quarterly review ({start} to {end}): the quarter's arc per pool, against the Nifty and the shadows"}


# ---- dates -------------------------------------------------------------------------------------------------------

def reviews_due(day):
    """Saturday's reviews: weekly always; monthly on the first Saturday of a month; quarterly when that month
    starts a quarter (January, April, July, October)."""
    due = ["weekly"]
    if day.day <= 7:
        due.append("monthly")
        if day.month in (1, 4, 7, 10):
            due.append("quarterly")
    return due


def period(kind, day):
    if kind == "weekly":
        return day - timedelta(days=7), day - timedelta(days=1)
    end = day.replace(day=1) - timedelta(days=1)
    if kind == "monthly":
        return end.replace(day=1), end
    return date(end.year, end.month - 2, 1), end


# ---- the data Claude sees ----------------------------------------------------------------------------------------

def _moves(block, names=None):
    """Latest value and its change over 1 day and about 1 month, per series of a {days, series} block."""
    days, out = (block or {}).get("days") or [], {}
    for name, vals in ((block or {}).get("series") or {}).items():
        pts = [(d, v) for d, v in zip(days, vals or []) if v is not None]
        if len(pts) < 2 or (names and name not in names):
            continue
        (d1, v1), (_, v0) = pts[-1], pts[-2]
        month = next((v for d, v in reversed(pts) if d <= (date.fromisoformat(d1) - timedelta(days=30)).isoformat()), pts[0][1])
        pct = lambda a, b: round((a / b - 1) * 100, 2) if b else None
        out[name] = {"as_of": d1, "value": round(v1, 2), "day_pct": pct(v1, v0), "month_pct": pct(v1, month)}
    return out


def _rows(desk, name, start=None, end=None, field="day"):
    rows = ((desk.get("datasets") or {}).get(name) or {}).get("rows") or []
    return [r for r in rows if (start is None or start <= (r.get(field) or "")[:10] <= end)]


def digest(kind, now, app, state, start=None, end=None):
    desk = storage.get_json(DESK, {}, store=app)
    day = now.date().isoformat()
    data = {"today": day, "markets": desk.get("markets"), "home": _moves(desk.get("home"))}
    if kind == "morning":
        data |= {"brief": storage.get_json(f"brief/{day}.json", store=state), "world": _moves(desk.get("world")),
                 "watchlist": _rows(desk, "watchlist")[:10]}
    elif kind == "evening":
        live = storage.get_json(LIVE, {}, store=app)
        data |= {"world": _moves(desk.get("world")), "day_by_pool": _rows(desk, "trading_daily", day, day),
                 "trades": _rows(desk, "trades", day, day, "trade_date"),
                 "intraday_now": {k: live.get(k) for k in ("indices", "intraday")} if live.get("day") == day else None,
                 "pools": desk.get("pools"), "shadows_today": _rows(desk, "shadow_intraday", day, day),
                 "shadow_board": _rows(desk, "shadow_board")[-10:]}
    else:
        s, e = start.isoformat(), end.isoformat()
        data |= {"period": [s, e], "world": _moves(desk.get("world")),
                 "days_by_pool": _rows(desk, "trading_daily", s, e), "trades": _rows(desk, "trades", s, e, "trade_date"),
                 "pool_days": _rows(desk, "pool_days", s, e), "by_setup": _rows(desk, "by_setup"),
                 "your_calls": _rows(desk, "your_calls"), "shadow_board": _rows(desk, "shadow_board")[-15:],
                 "forecast_check": _rows(desk, "forecast_check")}
    return data


# ---- checking Claude's answer ------------------------------------------------------------------------------------

def numbers(data):
    """Every number in the data, as text rounded three ways, so '₹1,28,450' or '2.3%' match 128450.0 or 2.31."""
    found = set()

    def add(x):
        for r in (0, 1, 2):
            found.add(f"{round(abs(x), r):.{r}f}")

    def walk(v):
        if isinstance(v, bool):
            return
        if isinstance(v, (int, float)):
            add(float(v))
        elif isinstance(v, str):
            for m in NUM.findall(v):
                add(float(m.replace(",", "")))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(data)
    return found


def _dec(text):
    return min(2, len(text.split(".")[1]) if "." in text else 0)


def _known(x, allowed):
    """x is (value, decimals quoted). It must equal a data number rounded to those decimals."""
    v, d = x
    # shortcut: day numbers, clock times and years always pass; a made-up count under 32 would too. Upgrade by
    # checking units if Claude starts inventing small counts.
    if d == 0 and (v < 32 or 2020 <= v <= 2035):
        return True
    return f"{abs(v):.{d}f}" in allowed


def _texts_and_numbers(slide):
    v = slide.get("visual") or {}
    texts = [slide.get("headline", ""), slide.get("text", ""), v.get("label", "")]
    nums = [v.get(k) for k in ("value", "delta_pct")]
    for item in v.get("items") or []:
        if v.get("type") == "list":
            texts += [str(item.get("label", "")), str(item.get("value", ""))]
        else:
            texts.append(str(item.get("label", "")))
            nums.append(item.get("value"))
    for side in ("before", "after"):
        if isinstance(v.get(side), dict):
            texts.append(str(v[side].get("label", "")))
            nums.append(v[side].get("value"))
    out = [(float(n), _dec(repr(float(n)).rstrip("0").rstrip("."))) for n in nums
           if isinstance(n, (int, float)) and not isinstance(n, bool)]
    out += [(float(m.replace(",", "")), _dec(m)) for t in texts for m in NUM.findall(str(t))]
    return texts, out


def _slide_shape(s):
    v = s.get("visual") if isinstance(s, dict) else None
    return (isinstance(s, dict) and isinstance(s.get("headline"), str) and isinstance(s.get("text"), str)
            and len(s["headline"]) <= 80 and len(s["text"]) <= 300 and isinstance(v, dict) and v.get("type") in VISUALS
            and all(isinstance(v.get(k), list) for k in ("items",) if v.get("type") in ("bars", "list")))


def check(raw, allowed):
    """Keep the slides that have the right shape, quote only known numbers and give no advice."""
    kept, notes = [], []
    for st in raw if isinstance(raw, list) else []:
        if not (isinstance(st, dict) and isinstance(st.get("title"), str) and isinstance(st.get("slides"), list)):
            notes.append("a story with the wrong shape")
            continue
        slides = []
        for sl in st["slides"][:5]:
            if not _slide_shape(sl):
                notes.append(f"{st['title']}: a slide with the wrong shape")
                continue
            texts, nums = _texts_and_numbers(sl)
            unknown = [n for n in nums if not _known(n, allowed)]
            if unknown:
                notes.append(f"{st['title']}: numbers not in the data ({', '.join(f'{n:g}' for n, _ in unknown[:3])})")
            elif any(ADVICE.search(t) for t in texts):
                notes.append(f"{st['title']}: advice")
            else:
                slides.append({k: sl[k] for k in ("headline", "text", "mood", "visual") if k in sl})
        if slides:
            kept.append({"id": re.sub(r"[^a-z0-9-]", "", str(st.get("id", "")).lower())[:30] or f"s{len(kept)}",
                         "title": st["title"][:40], "emoji": str(st.get("emoji", ""))[:4], "slides": slides})
    return kept, notes


# ---- plain-data stories when Claude fails ------------------------------------------------------------------------

def fallback(kind, data):
    if kind == "morning":
        slides = [{"headline": m["label"], "text": f"{m['label']} at {m['value']:,} ({m['change_pct']:+.2f}%) on {m.get('as_of', '')}.",
                   "mood": "up" if (m.get("change_pct") or 0) >= 0 else "down",
                   "visual": {"type": "big", "label": m["label"], "value": m["value"], "unit": "", "delta_pct": m["change_pct"]}}
                  for m in (data.get("markets") or [])[:5] if m.get("value") is not None and m.get("change_pct") is not None]
        return [{"id": "markets", "title": "Markets", "emoji": "📈", "slides": slides}] if slides else []
    rows = data.get("day_by_pool") if kind == "evening" else data.get("days_by_pool")
    totals = {}
    for r in rows or []:
        t = totals.setdefault(r["pool"], [0, 0.0])
        t[0] += r.get("trades") or 0
        t[1] += r.get("net_rs") or 0
    slides = [{"headline": pool.replace("_", "-").capitalize(), "text": f"{n} trades, ₹{net:,.2f} after charges.",
               "mood": "up" if net >= 0 else "down", "visual": {"type": "big", "label": "After charges", "value": round(net, 2), "unit": "₹"}}
              for pool, (n, net) in totals.items()]
    return [{"id": kind, "title": {"evening": "The day"}.get(kind, kind.capitalize()), "emoji": "🧾", "slides": slides}] if slides else []


# ---- making and saving -------------------------------------------------------------------------------------------

def make(kind, now, app, state, ask, start=None, end=None):
    data = digest(kind, now, app, state, start, end)
    what = WHAT[kind].format(start=start, end=end)
    prompt = PROMPT.format(count="2-4" if kind == "evening" else "3-5", what=what, data=json.dumps(data, default=str))
    try:
        answer = ask(prompt, timeout=600, model=MODELS[kind])
        m = re.search(r"\{.*\}", answer or "", re.S)
        kept, notes = check(json.loads(m.group(0)).get("stories") if m else None, numbers(data))
        if kept:
            return kept, {"source": "claude", "dropped": notes}
        why = "; ".join(notes) or "no stories in the answer"
    except (RuntimeError, ValueError, TimeoutError, OSError) as err:  # json errors are ValueErrors
        why = str(err)
    return fallback(kind, data), {"source": "fallback", "why": why[:300]}


def run(kind, now, app, state, ask=run_claude, sleep=time.sleep):
    if kind == "morning":  # the 08:40 brief usually lands within a minute or two; wait up to 3 minutes for it
        for _ in range(6):
            if storage.get_json(f"brief/{now.date().isoformat()}.json", store=state) is not None:
                break
            sleep(30)
    saved = storage.get_json(STORIES, {}, store=app)
    day = now.date()
    made_at = now.isoformat(timespec="minutes")
    if kind in ("morning", "evening"):
        found, info = make(kind, now, app, state, ask)
        daily = saved.get("daily") if (saved.get("daily") or {}).get("day") == day.isoformat() else {"day": day.isoformat()}
        daily[kind] = {"made_at": made_at, "stories": found}
        saved["daily"] = daily
        out = info | {"stories": len(found)}
    else:
        out = {"made": []}
        for review in reviews_due(day):
            start, end = period(review, day)
            found, info = make(review, now, app, state, ask, start, end)
            saved[review] = {"made_at": made_at, "made_on": day.isoformat(), "period": [start.isoformat(), end.isoformat()],
                             "stories": found}
            out["made"].append(review)
            out[review] = info | {"stories": len(found)}
        out |= {"source": out[out["made"][0]]["source"]}
    storage.put_json(STORIES, saved, store=app)
    return out


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else ""
    if which not in ("morning", "evening", "reviews"):
        sys.exit("usage: python -m appdata.stories morning|evening|reviews")
    print(json.dumps(run(which, datetime.now(IST), storage.S3(os.environ["UPX_APP_BUCKET"]),
                         storage.S3(os.environ["UPX_STATE_BUCKET"])), default=str))

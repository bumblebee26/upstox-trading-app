"""The swing and long-term pools: one job each weekday evening (20:45 IST, after the 20:05 lakehouse load), and
Saturdays for long-term.

Each run, for one pool:
1. Fill yesterday's decisions at today's open (with slippage and Upstox charges; the risk gate runs again).
2. Fire stops on today's close.
3. Decide (swing every trading day; long-term on Saturdays, or on a weekday when a holding has news):
   code picks candidates on fundamentals and news (owner, 13 Dec: no council). Swing: the lakehouse's gold
   watchlist (trend, volume, 52-week highs), without loss-makers or heavy borrowers. Long-term: quality at a fair
   price from Upstox's key ratios. Each candidate carries its news, filings, big deals and next results date.
   Claude (Opus) decides alone; every buy must name a fundamental fact and a news, filing or deal fact, and the
   stock must have one on record. The risk gate checks every buy.
4. The final plan becomes tomorrow's orders: buys sized by the risk gate, sells, stops (tighten only).

  python -m trader.pools swing|long_term
"""
import json
import logging
import re
import time
import sys
from datetime import datetime, timedelta, timezone

from core import costs, journal, storage, upstox
from trader import facts, ledger, lessons, messages, rank, risk, telegram, universe
from trader.council import run_claude

log = logging.getLogger("upx")
IST = timezone(timedelta(hours=5, minutes=30))
NAMES = {"swing": "📈 Swing", "long_term": "🌳 Long-term"}
OBJECTIVE = {"swing": "the highest profit per position over a hold of days to a few weeks",
             "long_term": "the highest profit per position over months to years, buying quality at a fair price"}

_DECIDE = """You are the trader for a PAPER {pool} stock pool on NSE (dummy money). Objective: {objective}, after
costs. Code enforces the limits: {limits}. Stops may only be tightened, never widened.
From the holdings and the candidates below, give your plan as one JSON object and nothing else:
{{"buys": [{{"symbol", "stop", "target", "fundamental", "news", "why"}}], "sells": [{{"symbol", "why"}}],
"stops": [{{"symbol", "new_stop", "why"}}], "notes": "<one sentence>"}}
Buy only from the candidates; every buy needs a stop below today's close and a target above it, "fundamental": the
fact from its ratios or balance sheet you rely on, and "news": the news item, filing or big deal it rests on (from
the context, not memory). A results date within days is a risk to name in "why". Sell a holding whose story broke.
"lessons" are mistakes this pool made in its last trades: a buy that matches one must say in "why" how it differs.
{extra}CONTEXT: {context}"""
PLAN_KEYS = ("buys", "sells", "stops", "notes")
INPUTS = "brief/pools.json"   # written by the 20:05 lakehouse export (appdata/export.py)
WAIT_MIN = 30                 # how long to wait for today's export before using the last one
MAX_LEVERAGE = 2.0            # total liabilities / equity; Financial Services (banks, lenders) are exempt
MIN_FACT_CHARS = 8
# Review 2 (24 Dec): VAML and IRCTC were bought on a coming buyback and a coming dividend.
EVENT = re.compile(r"buyback|buy-back|dividend|record date|board meeting|results? (date|on|due)|bonus|split", re.I)


def extra_rules(pool):
    """Pool-only rules for the prompt (review 2, 24 Dec)."""
    if pool != "long_term":
        return ""
    return ("A buy may not rest on a near-term event (a buyback, dividend, results or board meeting): \"news\" must be about "
            "the business itself, or the fundamental fact must carry the buy alone; name any such event in \"why\" as a "
            "risk. \"trend_200d\" on a candidate that isn't \"ok\" means code will refuse the buy.\n")


def long_term_trend(candles, price):
    """None when a long-term buy may go ahead, else why not (review 2, 24 Dec: VAML had no 200-day history and was
    falling). It needs 200 days of prices, and the price above its 200-day average or the 50-day average above the
    200-day one (not in a downtrend)."""
    closes = [c["close"] for c in candles or []]
    if len(closes) < 200:
        return f"only {len(closes)} days of prices; it waits for 200"
    a200, a50 = sum(closes[-200:]) / 200, sum(closes[-50:]) / 50
    if price > a200 or a50 > a200:
        return None
    return f"below its 200-day average (₹{a200:,.2f}) with the 50-day average under it: a downtrend"


def ai_plan(pool, context):
    rules = risk.POOLS[pool]
    limits = (f"at most {rules['max_open']} holdings, {rules['max_position_pct']:g}% of the pool per stock"
              + (f", stop no more than {rules['floor_pct']:g}% below the entry" if rules["floor_pct"] else ""))
    text = run_claude(_DECIDE.format(pool=pool, objective=OBJECTIVE[pool], limits=limits, extra=extra_rules(pool),
                                     context=json.dumps(context, separators=(",", ":"))), 240, "opus")
    return parse_plan(text)


def parse_plan(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    d = json.loads(m.group(0)) if m else None
    if not isinstance(d, dict):
        raise ValueError("no JSON plan")
    return {k: d.get(k) or ([] if k != "notes" else "") for k in PLAN_KEYS}


def leverage(balance_sheet):
    """Total liabilities over equity (assets less liabilities) for the latest year, or None.
    shortcut: Upstox's balance sheet has no borrowings line, so payables count as debt here; a cap of 2 allows for
    that (owner agreed 13 Dec to "debt to equity under 1"; revisit if Upstox adds borrowings)."""
    h = ((balance_sheet or {}).get("history") or [{}])[0]
    try:
        assets, liab = float(h["total_asset"]), float(h["total_liability"])
    except (KeyError, TypeError, ValueError):
        return None
    return round(liab / (assets - liab), 2) if assets > liab else float("inf")


class DeliveryPool:
    def __init__(self, pool, store=None, data_dir=None, now=None, ux=upstox, tg=telegram, decide_fn=ai_plan,
                 charges=costs.order, members=None, sleep=time.sleep):
        self.pool, self.key = pool, f"state/{pool}.json"
        self.store = store or storage.backend()
        self.data_dir = data_dir
        self.now = now or (lambda: datetime.now(IST).replace(tzinfo=None))
        self.ux, self.tg, self.decide_fn, self.charges, self.sleep = ux, tg, decide_fn, charges, sleep
        self.members = members
        self.notes = []
        self.decide_now = False  # a hand-started run may decide on any trading day (--decide-now)

    def _journal(self, event, **fields):
        journal.append(self.day, event, base_dir=self.data_dir, mirror=self.store, name=self.pool, pool=self.pool,
                       **fields)

    def _gate(self, sym, entry, stop, target):
        key = self.ins["eq"][sym]["key"]
        return risk.gate(self.state, symbol=sym, side="BUY", entry=entry, stop=stop, target=target,
                         sector=self.members.get(sym, {}).get("industry", "Other"), now=self.now(),
                         round_trip_charges=lambda q: self._round_trip(key, q, entry, target),
                         tradable=sym in self.members)

    def _round_trip(self, key, qty, entry, exit_price):
        a = self.charges(key, qty, self.pool, "BUY", entry)
        b = self.charges(key, qty, self.pool, "SELL", exit_price)
        return None if a is None or b is None else a + b

    def _exit(self, sym, price, reason, why):
        p = self.state["positions"][sym]
        fill = ledger.slip(price, "SELL")
        charges = self.charges(p["key"], p["qty"], self.pool, "SELL", fill)
        net = ledger.close_position(self.state, sym, fill, charges=charges or 0.0, now=self.now(), reason=reason)
        self._journal("exit", symbol=sym, qty=p["qty"], price=fill, net_rs=net, reason=reason, why=why,
                      charges_rs=charges, charges_pending=charges is None)
        self.notes.append(messages.exit_note(sym, p["qty"], fill, net, why))

    def run_day(self):
        now = self.now()
        self.day = now.date().isoformat()
        closed = [h for h in self.ux.holidays() if h.get("date") == self.day and h.get("holiday_type") ==
                  "TRADING_HOLIDAY" and "NSE" in (h.get("closed_exchanges") or [])]
        weekend = now.weekday() >= 5
        if closed and not weekend:
            return {"skipped": closed[0].get("description", "NSE holiday")}
        if weekend and not (self.pool == "long_term" and now.weekday() == 5):
            return {"skipped": "weekend"}
        trading_day = not weekend
        self.ins = self.ux.instruments()
        if self.members is None:
            self.members = universe.nifty500(store=self.store)
        journal.restore(self.day, base_dir=self.data_dir, mirror=self.store, name=self.pool)
        self.state = storage.get_json(self.key, store=self.store) or ledger.new_pool(self.pool)
        self.state.setdefault("pending", [])
        if trading_day:
            ledger.new_day(self.state, now.date())
        held = {s: p for s, p in self.state["positions"].items()}
        keys = {s: self.ins["eq"][s]["key"] for s in set(held) | {o["symbol"] for o in self.state["pending"]}
                if s in self.ins["eq"]}
        quotes = {s: q for s, q in ((s, self.ux.quotes([k]).get(k)) for s, k in keys.items()) if q}

        if trading_day:
            self._fill_pending(quotes)
            for sym, p in list(self.state["positions"].items()):  # stops on today's close
                close = (quotes.get(sym) or {}).get("last_price")
                if close is not None and close <= p["stop"]:
                    self._exit(sym, close, "stop", "closed under its stop")
            # The balance changes only when something is sold; value also counts what is held, at today's close
            # (a holding without a price today counts at its buy price), so the app and shadows compare like for like.
            self.state["value"] = round(self.state["balance"] + sum(
                ((quotes.get(sym) or {}).get("last_price", p["fill_price"]) - p["fill_price"]) * p["qty"]
                for sym, p in self.state["positions"].items()), 2)
            self.state["value_day"] = self.day
        storage.put_json(self.key, self.state, store=self.store)  # fills and stops are saved before any decision
        decided = None
        try:
            if self._decision_day(now, trading_day):
                decided = self._decide(quotes, trading_day)
        except Exception as err:  # noqa: BLE001 - a failed decision must never lose the day's fills
            log.exception("decision failed")
            self.state["pending"] = []
            self.notes.append(f"⚠️ decision failed ({type(err).__name__}: {str(err)[:120]}); no new orders today")
            self._journal("decision_failed", error=str(err)[:300])
        storage.put_json(self.key, self.state, store=self.store)
        self._report(decided)
        return {"pending": self.state["pending"], "notes": self.notes, "decided": decided is not None}

    def _fill_pending(self, quotes):
        for order in self.state["pending"]:
            sym, q = order["symbol"], quotes.get(order["symbol"])
            if not q:
                self.notes.append(f"{sym}: no price today, order dropped")
                continue
            open_ = (q.get("ohlc") or {}).get("open") or q["last_price"]
            if order["side"] == "SELL":
                if sym in self.state["positions"]:
                    self._exit(sym, open_, "ai_sell", order["why"])
                continue
            fill = ledger.slip(open_, "BUY")
            g = self._gate(sym, fill, order["stop"], order["target"])  # the limits may have changed overnight
            if not g.allowed:
                self.notes.append(f"{sym}: buy not filled ({g.reason})")
                self._journal("blocked_by_risk_gate", symbol=sym, reason=g.reason, at="fill")
                continue
            qty = min(order["qty"], g.qty)
            key = self.ins["eq"][sym]["key"]
            charges = self.charges(key, qty, self.pool, "BUY", fill)
            if charges is None:
                self.notes.append(f"{sym}: buy not filled (Upstox charges unavailable)")
                continue
            ledger.open_position(self.state, sym, "BUY", qty, fill, order["stop"], order["target"],
                                 self.members.get(sym, {}).get("industry", "Other"), charges=charges, now=self.now())
            self.state["positions"][sym].update(key=key, why=order["why"], fundamental=order.get("fundamental"),
                                                news=order.get("news"))
            self._journal("fill", symbol=sym, side="BUY", qty=qty, price=fill, stop=order["stop"], charges_rs=charges, why=order["why"],
                          fundamental=order.get("fundamental"), news=order.get("news"))
            self.notes.append(f"Bought {sym} {qty} @ {messages.inr(fill)} (🛑 {messages.inr(order['stop'])})")
        self.state["pending"] = []

    def _decision_day(self, now, trading_day):
        if self.pool == "swing" or (self.decide_now and trading_day):
            return trading_day
        if now.weekday() == 5:
            return True
        keys = [p["key"] for p in self.state["positions"].values() if p.get("key")]
        cutoff = (now - timedelta(days=1)).timestamp() * 1000
        news = self.ux.news(keys) if keys else {}
        return any((i.get("published_time") or 0) >= cutoff for items in news.values() for i in items)

    def _inputs(self, trading_day):
        """Today's lakehouse inputs; on a trading day wait up to WAIT_MIN minutes for the 20:05 export."""
        for _ in range(WAIT_MIN if trading_day else 0):
            got = storage.get_json(INPUTS, store=self.store) or {}
            if got.get("exported_on") == self.day:
                return got
            self.sleep(60)
        got = storage.get_json(INPUTS, store=self.store) or {}
        if trading_day:
            when = datetime.fromisoformat(got["exported_on"]).strftime("%-d %b") if got.get("exported_on") else "none"
            self.notes.append(f"⚠️ today's lakehouse load was late: lakehouse data from {when}")
        return got

    def _daily_for(self, symbols):
        today, daily = self.now().date(), {}
        for sym in symbols:
            if sym in self.ins["eq"]:
                try:
                    daily[sym] = self.ux.historical_candles(self.ins["eq"][sym]["key"], "days", 1,
                                                            today - timedelta(days=400), today)
                except (RuntimeError, upstox.UpstoxError) as err:
                    log.warning("daily candles for %s failed: %s", sym, err)
        return daily

    def _report_of(self, sym, kind, **params):
        try:
            return self.ux.fundamentals(self.ins["eq"][sym]["isin"], kind, **params)
        except (RuntimeError, upstox.UpstoxError, KeyError) as err:
            log.warning("%s for %s failed: %s", kind, sym, err)
            return None

    def _swing_candidates(self, inputs):
        rows = []
        for r in inputs.get("watchlist") or []:
            sym = r.get("symbol")
            if sym not in self.members or sym not in self.ins["eq"] or r.get("near_low") or \
                    not (r.get("trend") == "up" or r.get("near_high")):
                continue
            ratios = {x.get("name"): x for x in self._report_of(sym, "key-ratios") or []}
            pe = rank.num(ratios.get("P/E", {}).get("company_value"))
            if pe is not None and pe <= 0:
                continue  # loss-making
            lev = None
            if self.members[sym].get("industry") != "Financial Services":
                lev = leverage(self._report_of(sym, "balance-sheet", type="consolidated"))
                if lev is not None and lev >= MAX_LEVERAGE:
                    continue
            rows.append({"symbol": sym, "close": r.get("close"), "gold_reason": r.get("reason"), "trend": r.get("trend"),
                         "score": r.get("score"), "pe": pe, "sector_pe": rank.num(ratios.get("P/E", {}).get("sector_value")),
                         "roce_pct": rank.num(ratios.get("ROCE", {}).get("company_value")),
                         "roe_pct": rank.num(ratios.get("ROE", {}).get("company_value")), "liabilities_to_equity": lev})
            if len(rows) == 10:
                break
        return rows

    def _long_term_candidates(self):
        ratios = {sym: self._report_of(sym, "key-ratios") for sym in self.members if self.ins["eq"].get(sym, {}).get("isin")}
        return rank.long_term(ratios, top=10)

    def _candidates(self, inputs):
        """Up to 10 candidates, each with its news (Upstox, 3 days), filings (10 days), big deals and next results."""
        cands = self._swing_candidates(inputs) if self.pool == "swing" else self._long_term_candidates()
        syms = [c["symbol"] for c in cands]
        cutoff = (self.now() - timedelta(days=3)).timestamp() * 1000
        news = self.ux.news([self.ins["eq"][s]["key"] for s in syms]) if syms else {}
        for c in cands:
            sym = c["symbol"]
            c["news"] = [i.get("heading") for i in news.get(self.ins["eq"][sym]["key"], [])
                         if (i.get("published_time") or 0) >= cutoff][:3]
            c["filings"] = [{k: f.get(k) for k in ("filed_at", "what", "detail")}
                            for f in inputs.get("filings") or [] if f.get("symbol") == sym][:3]
            c["deals"] = [{k: d.get(k) for k in ("day", "kind", "client", "side", "value_cr")}
                          for d in inputs.get("deals") or [] if d.get("symbol") == sym][:3]
            c["results_on"] = next((m["day"] for m in inputs.get("meetings") or [] if m.get("symbol") == sym
                                    and "result" in (m.get("purpose") or "").lower()), None)
        # Daily prices only for the picks and holdings, so the AI can place stops and targets.
        return cands, self._daily_for(set(syms) | set(self.state["positions"]))

    def _decide(self, quotes, trading_day):
        cands, daily = self._candidates(self._inputs(trading_day))
        on_record = {c["symbol"] for c in cands if c["news"] or c["filings"] or c["deals"]}
        close = {s: q["last_price"] for s, q in quotes.items()}
        # One price for the AI: Upstox's, like its daily prices and the risk gate. On 16 Dec the watchlist's close
        # (PWL ₹139.6) and Upstox's (₹145.32) differed; a gap over 1% is flagged so the cause can be found.
        by_key = {self.ins["eq"][c["symbol"]]["key"]: c for c in cands}
        for key, q in (self.ux.quotes(list(by_key)) if by_key else {}).items():
            c, lp = by_key.get(key), q.get("last_price")
            if c is None or not lp:
                continue
            if c.get("close") and abs(lp / c["close"] - 1) > 0.01:
                gap = f"⚠️ {c['symbol']}: watchlist close ₹{c['close']:.2f}, Upstox ₹{lp:.2f}; Upstox's is used"
                log.warning(gap)
                self.notes.append(gap)
            c["close"] = lp
        for c in cands:
            close.setdefault(c["symbol"], c.get("close"))
            if self.pool == "long_term":  # the AI sees the code's trend check before it picks
                c["trend_200d"] = long_term_trend(daily.get(c["symbol"]), close.get(c["symbol"]) or 0) or "ok"
        held = {s: {"qty": p["qty"], "entry": p["fill_price"], "stop": p["stop"], "target": p["target"],
                    "close": close.get(s), "since": p["opened_at"][:10]} for s, p in self.state["positions"].items()}
        context = {"pool": self.pool, "date": self.day, "balance": self.state["balance"],
                   "free_cash": round(ledger.free_margin(self.state), 2), "holdings": held, "candidates": cands,
                   "lessons": lessons.active(self.pool, self.store, self.now().date()),
                   "daily": {s: facts.packet(s, [], d, {"last_price": close.get(s)})["tf"]["daily"]
                             for s, d in daily.items() if s in held or s in {c["symbol"] for c in cands}}}
        final = self.decide_fn(self.pool, context)
        self._journal("decision", plan=final, final=final, context=context)

        for s in final.get("stops") or []:
            sym = s.get("symbol")
            try:
                ledger.move_stop(self.state, sym, float(s["new_stop"]))
                self.notes.append(f"{sym} 🛑 now {messages.inr(float(s['new_stop']))}")
            except risk.RuleBroken:
                self.notes.append(f"{sym}: stop move refused (stops never widen)")
            except (KeyError, TypeError, ValueError):
                self.notes.append(f"{sym}: stop move ignored (not held or no price)")
        pending = [{"side": "SELL", "symbol": s["symbol"], "why": s.get("why", "")} for s in final.get("sells") or []
                   if s.get("symbol") in self.state["positions"]]
        for b in final.get("buys") or []:
            sym = b.get("symbol")
            try:
                stop, target, price = float(b["stop"]), float(b["target"]), close[sym]
            except (KeyError, TypeError, ValueError):
                self.notes.append(f"{sym}: buy ignored (needs a stop, a target and a price)")
                continue
            if min(len(str(b.get("fundamental") or "").strip()), len(str(b.get("news") or "").strip())) < MIN_FACT_CHARS:
                self.notes.append(f"{sym}: buy refused (needs a fundamental and a news fact)")
                continue
            if sym not in on_record:
                self.notes.append(f"{sym}: buy refused (no news, filing or deal on record)")
                continue
            if self.pool == "long_term":
                why_not = long_term_trend(daily.get(sym), price)
                if why_not:
                    self.notes.append(f"{sym}: buy refused ({why_not})")
                    continue
                if EVENT.search(str(b["news"])):  # flagged, not refused: the AI judges whether the buy rests on it alone
                    self.notes.append(f"⚠️ {sym}: the news fact is an upcoming event ({str(b['news'])[:80]}); "
                                      "check the buy doesn't rest on it alone")
            g = self._gate(sym, price, stop, target)
            if not g.allowed:
                self.notes.append(f"{sym}: buy refused by the risk gate ({g.reason})")
                continue
            pending.append({"side": "BUY", "symbol": sym, "qty": g.qty, "stop": stop, "target": target,
                            "why": b.get("why", ""), "fundamental": b["fundamental"], "news": b["news"]})
        self.state["pending"] = pending
        if final.get("notes"):
            self.notes.append(f"Plan: {final['notes']}")
        return final

    def _report(self, decided):
        lines = [f"{NAMES[self.pool]} · {self.now():%d %b} · {messages.inr(self.state['balance'])} · "
                 f"today {messages.inr(self.state['realized_today'], sign=True)}"]
        if self.state["positions"] and self.state.get("value") is not None:
            lines.append(f"{messages.inr(self.state['value'])} value with holdings at today's close")
        lines += self.notes
        orders = [f"{o['side']} {o['symbol']}" + (f" {o['qty']} (🛑 {messages.inr(o['stop'])})" if o["side"] == "BUY"
                                                    else "") for o in self.state["pending"]]
        if decided is not None:
            lines.append("Next open: " + (", ".join(orders) if orders else "no orders"))
        held = ", ".join(f"{s} {p['qty']}" for s, p in self.state["positions"].items())
        lines.append(f"Holding: {held or 'cash only'}")
        for sym in dict.fromkeys(o["symbol"] for o in self.state["pending"]):  # plain links, so TFeed can open them
            info = self.ins["eq"].get(sym) or {}
            if info.get("isin"):
                lines.append(f"{sym} Upstox ↗ {upstox.stock_link(info.get('name') or sym, info['isin'])}")
        rid = f"{self.pool}-{self.day}"
        self.tg.send("\n".join(lines), buttons=[[("👍", f"rate:{rid}:up"), ("👎", f"rate:{rid}:down")]])


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name not in ("swing", "long_term"):
        sys.exit("usage: python -m trader.pools swing|long_term [--decide-now]")
    job = DeliveryPool(name)
    job.decide_now = "--decide-now" in sys.argv
    print(json.dumps(job.run_day(), default=str)[:2000])

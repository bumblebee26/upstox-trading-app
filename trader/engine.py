"""The intraday engine: what each MCP tool does. The AI decides; this code checks, fills, guards and records.

Flow from 14 Dec (owner, 12 Dec): build_list (after the pre-open auction, then 09:30, 10:30 and 12:30) -> the AI
picks a watchlist with a reason each -> scan_setups on every 5-minute close (the shadows' core entries E02, E04,
E05, E09) -> the AI takes a signal (risk gate, no council) or vetoes it naming a fact. Exits: the rule the shadows
chose for the setup (trader/exits.py), run by code every minute; the AI may tighten or exit early, never widen.
Everything squares off at 15:15. Every decision is journaled with its facts packet, so it can be replayed.
review_trade and place_trade remain for scripts/replay.py.
"""
import logging
import time
from datetime import date, datetime, timedelta, timezone

from core import costs, journal, nse, storage, upstox
from shadows import intraday as si
from trader import council, exits, facts, ledger, lessons, messages, rank, risk, screen, telegram, universe

log = logging.getLogger("upx")
IST = timezone(timedelta(hours=5, minutes=30))
POOL = "intraday"
STATE_KEY = "state/intraday.json"
TRACK_KEY = "state/track.json"
HEARTBEAT_KEY = "state/heartbeat-intraday.json"  # the session's "still alive" mark, read by the AWS guardian
HEARTBEAT_EVERY_MIN = 4
ENTRY_TOLERANCE_PCT = 0.3
REVIEW_EXPIRY_MIN = 10  # a review older than this must be done again before placing
STALE_MIN = 15          # no new entry when the stock's last 1-minute candle is older than this
BREAKER_PCT = 12.0      # no new entry once the pool is this far below its best balance (until /resume)
# The win rate a trade needs to pay off after costs: a target hit pays rr - cost_r, a stop costs 1 + cost_r, so
# break-even is (1 + cost_r) / (1 + rr). For the bar, rr counts at most BAR_RR_CAP (a far target is no easier to
# reach, so it may not lower the bar), and the AI takes a trade only from TAKE_MARGIN_PTS above it.
BAR_RR_CAP, TAKE_MARGIN_PTS = 2.5, 5
LOW_COST_SHARE_PCT = 20  # the playbook's aim for costs as a share of the risk (the gate's hard limit stays 30%)
SQUARE_OFF = (15, 15)  # 5 minutes before Upstox's intraday auto square-off (15:20 from 7 Dec 2026)
# The playbook's setups (.claude/skills/intraday-playbook/SKILL.md). review_trade takes only these names, so the
# results "by setup" and the council's base rate group trades instead of giving each its own line.
SETUPS = ("Opening range breakout", "VWAP reclaim", "VWAP loss", "Previous day high break", "Previous day low break",
          "Gap and go", "Gap fade", "First pullback", "Inside bar breakout", "NR7 breakout", "Level reaction",
          "Mean reversion")
APPROVAL_WAIT_SEC = 180
LIST_SIZE = 20
VOTE_HOURS = 24  # a 👍/👎 counts for this long after the trade's message, then voting closes
PREOPEN_DONE = (9, 13)    # NSE pre-open (from 7 Sep 2026): orders until a random close 9:08-9:10, matching to 9:12
SIGNAL_EXPIRY_MIN = 5     # a signal is good until the next 5-minute close
CORE_ENTRIES = ("E02", "E04", "E05", "E09")


class Engine:
    def __init__(self, store=None, data_dir=None, now=None, ux=upstox, tg=telegram, council_fn=council.review,
                 charges=costs.order, sleep=time.sleep, members=None, filings=nse.filings):
        self.store = store or storage.backend()
        self.data_dir = data_dir
        self.now = now or (lambda: datetime.now(IST).replace(tzinfo=None))
        self.ux, self.tg, self.council_fn, self.charges, self.sleep = ux, tg, council_fn, charges, sleep
        self.members, self.filings = members, filings
        self._daily, self._market, self._answers = {}, {}, {}
        self._beat = None
        self._warm = {}
        self._fund = {}    # symbol -> passes the fundamentals floor
        self.exit_choice = {}
        self.lessons = []  # the fortnightly lessons in force (trader/lessons.py), read at start_day
        self._looked = {}  # symbol -> when the AI first looked today, when its last facts were ready, how long they took

    # ---- state ---------------------------------------------------------------------------------------------
    def _day(self):
        return self.now().date().isoformat()

    def _link(self, symbol):
        info = (getattr(self, "ins", None) or {}).get("eq", {}).get(symbol)
        return upstox.stock_link(info.get("name") or symbol, info["isin"]) if info and info.get("isin") else None

    def _save(self):
        storage.put_json(STATE_KEY, self.state, store=self.store)

    def _journal(self, event, **fields):
        return journal.append(self._day(), event, base_dir=self.data_dir, mirror=self.store, pool=POOL, **fields)

    def load(self):
        """The pool's saved state, today's journal and the track record; no market calls (the AWS responder
        and guardian use this too). The journal must be restored before anything is appended to it."""
        self.state = storage.get_json(STATE_KEY, store=self.store) or ledger.new_pool(POOL)
        for k, v in (("auto", True), ("reviews", {}), ("msg_index", {}), ("tg_offset", 0), ("list", {}),
                     ("watchlist", {}), ("signals", {}), ("signalled", []), ("traded", []), ("reasons", {})):
            self.state.setdefault(k, v)
        journal.restore(self._day(), base_dir=self.data_dir, mirror=self.store)
        self.track = storage.get_json(TRACK_KEY, [], store=self.store)

    def start_day(self):
        """Load the pool (or start it), restore today's journal, set today's risk from India VIX.
        On an NSE trading holiday it says so on Telegram and returns {"holiday": name}: no session."""
        day = self.now().date()
        closed = [h for h in self.ux.holidays() if h.get("date") == day.isoformat()
                  and h.get("holiday_type") == "TRADING_HOLIDAY" and "NSE" in (h.get("closed_exchanges") or [])]
        late = (self.now().hour, self.now().minute) >= (15, 20)
        if closed or day.weekday() >= 5 or late:
            name = (closed[0].get("description", "NSE holiday") if closed else "weekend" if day.weekday() >= 5
                    else "market closed for the day")
            self.tg.send(f"🏖 No session today: {name}." if name != "market closed for the day" else "🏖 No session: the market has closed for the day.")
            return {"holiday": name}
        self.load()
        self.ins = self.ux.instruments()
        if self.members is None:
            self.members = universe.nifty500(store=self.store)
        new = self.state["day"] != day.isoformat()
        vix_key = self.ins["index"].get("India VIX")
        vix = self.ux.quotes([vix_key]).get(vix_key, {}).get("last_price") if vix_key else None
        ledger.new_day(self.state, day, vix=vix)
        if new:
            self.state.update(reviews={}, list={}, watchlist={}, signals={}, signalled=[], traded=[], reasons={})
            self.state["msg_index"] = {m: v for m, v in self.state["msg_index"].items()  # kept while votes are open
                                       if isinstance(v, list) and not self._vote_closed(datetime.fromisoformat(v[1]))}
        self.exit_choice = (storage.get_json(exits.CHOICE_KEY, store=self.store) or {}).get("choice") or {}
        self.lessons = lessons.active("intraday", self.store, day)
        self.monitor_once()  # stops touched while no session was running (between morning and afternoon)
        for sym, p in list(self.state["positions"].items()):
            if p["opened_at"][:10] < day.isoformat():  # an afternoon session that never ran: never hold overnight
                self.exit_position(sym, why="carried overnight; intraday positions close at the next start",
                                   reason="carried_over")
        self._save()
        if new:  # the afternoon session starts the same day again; the owner needs the line once
            self.tg.send(f"☀️ {day:%a %d %b} · intraday {messages.inr(self.state['balance'])} · "
                         f"risk {self.state['day_risk_pct']}% a trade (India VIX {vix if vix is not None else 'unknown'})")
        return dict(ledger_view(self.state), lessons=self.lessons)

    # ---- market data -------------------------------------------------------------------------------------------
    def _key(self, symbol):
        info = self.ins["eq"].get(symbol)
        if not info:
            raise KeyError(f"{symbol} is not an NSE stock in today's instrument list")
        return info["key"]

    def _sector(self, symbol):
        return (self.members.get(symbol) or {}).get("industry", "Other")

    def _daily_candles(self, symbol):
        if symbol not in self._daily:
            today = self.now().date()
            self._daily[symbol] = self.ux.historical_candles(self._key(symbol), "days", 1, today - timedelta(days=400),
                                                             today - timedelta(days=1))
        return self._daily[symbol]

    def _warm_1m(self, symbol, daily):
        """The previous trading day's 1-minute candles (one call per stock per day), so the 5m and 15m indicators
        are ready at 09:15. A failure gives [] and the indicators simply warm up later in the day."""
        if symbol not in self._warm:
            day = date.fromisoformat(daily[-1]["ts"][:10]) if daily else None
            try:
                self._warm[symbol] = self.ux.historical_candles(self._key(symbol), "minutes", 1, day, day) if day else []
            except (RuntimeError, upstox.UpstoxError) as err:
                log.warning("warm-up candles for %s failed: %s", symbol, err)
                self._warm[symbol] = []
        return self._warm[symbol]

    def _index_1m(self, name):
        slot = (name, self.now().strftime("%H%M")[:3] + str(self.now().minute // 5))  # refreshed each 5 minutes
        if slot not in self._market:
            key = self.ins["index"].get(name)
            self._market[slot] = self.ux.intraday_candles(key, 1) if key else None
        return self._market[slot]

    def get_facts(self, symbol, quote=None):
        t0 = self.now()
        key = self._key(symbol)
        quote = quote or self.ux.quotes([key])[key]
        daily = self._daily_candles(symbol)
        packet = facts.packet(symbol, self.ux.intraday_candles(key, 1), daily, quote,
                              nifty_1m=self._index_1m("Nifty 50"),
                              sector_1m=self._index_1m(universe.sector_index(self._sector(symbol))),
                              warm_1m=self._warm_1m(symbol, daily))
        packet["filings"] = self.filings(symbol)  # NSE filings of the last 2 days (results, orders, board outcomes)
        # The tightest stop that keeps costs (charges + slippage + spread) at most 20% of the risk with a 2R target:
        # a tighter stop buys more shares, so costs eat more of the trade (playbook: stops and costs).
        price = quote.get("last_price")
        est = lambda entry, target: lambda q: (costs.intraday_estimate(q, "BUY", entry)
                                               + costs.intraday_estimate(q, "SELL", target))
        packet["costs"] = {"max_cost_share_pct": LOW_COST_SHARE_PCT, "min_stop_pct": risk.min_stop_pct(
            self.state, entry=price, side="BUY", max_share_pct=LOW_COST_SHARE_PCT, charges_for=est, now=self.now(),
            half_spread=_half_spread(quote)) if price else None}
        t1 = self.now()
        seen = self._looked.setdefault(symbol, {"start": t0})
        seen.update(end=t1, facts_s=round((t1 - t0).total_seconds(), 1))
        return packet

    def screen(self, top=20):
        """Every NSE stock through the guardrails; the best `top`, with fresh news counted."""
        self.monitor_once()
        eq = self.ins["eq"]
        by_key = {v["key"]: s for s, v in eq.items()}
        quotes = {by_key[k]: q for k, q in self.ux.quotes(list(by_key)).items() if k in by_key}
        base = self._baseline()
        core = set(self.members)
        first = screen.shortlist(quotes, base, core, set(), self.now(), top=30)
        cutoff = (self.now() - timedelta(hours=1)).timestamp() * 1000
        news = self.ux.news([eq[r["symbol"]]["key"] for r in first]) if first else {}
        fresh = {by_key[k] for k, items in news.items() if k in by_key and
                 any((i.get("published_time") or 0) >= cutoff for i in items)}
        rows = screen.shortlist(quotes, base, core, fresh, self.now(), top=top)
        self._journal("screen", top=[r["symbol"] for r in rows])
        return rows

    def _fundamentals_ok(self, symbol):
        """The fundamentals floor: drop a loss-making company (P/E at or below 0). Unknown counts as OK."""
        if symbol not in self._fund:
            try:
                ratios = {r.get("name"): r for r in self.ux.fundamentals(self.ins["eq"][symbol]["isin"], "key-ratios") or []}
                pe = rank.num((ratios.get("P/E") or {}).get("company_value"))
            except Exception as err:  # noqa: BLE001 - the floor is a filter, never a reason to stop the list
                log.warning("key ratios for %s failed: %s", symbol, err)
                pe = None
            self._fund[symbol] = pe is None or pe > 0
        return self._fund[symbol]

    def build_list(self):
        """Today's opening list: after the pre-open auction (09:13) by gap, pre-open volume and overnight news;
        later (09:30, 10:30, 12:30) also by relative volume, the move from the open, the side of VWAP and strength
        against the sector index. Loss-making companies are dropped. Up to 20 rows with code's reasons."""
        now = self.now()
        if (now.hour, now.minute) < PREOPEN_DONE:
            self.wait_until(now.replace(hour=PREOPEN_DONE[0], minute=PREOPEN_DONE[1], second=0, microsecond=0))
            now = self.now()
        self.monitor_once()
        preopen = (now.hour, now.minute) < (9, 15)
        eq = self.ins["eq"]
        by_key = {v["key"]: s for s, v in eq.items()}
        quotes = {by_key[k]: q for k, q in self.ux.quotes(list(by_key)).items() if k in by_key}
        base, core = self._baseline(), set(self.members)
        first = screen.shortlist(quotes, base, core, set(), now, top=60, preopen=preopen)
        cutoff = (now - timedelta(hours=18 if preopen else 2)).timestamp() * 1000  # overnight news before the open
        news = self.ux.news([eq[r["symbol"]]["key"] for r in first]) if first else {}
        fresh = {by_key[k] for k, items in news.items() if k in by_key and
                 any((i.get("published_time") or 0) >= cutoff for i in items)}
        sector_move = {}
        if not preopen and first:
            names = {r["symbol"]: universe.sector_index(self._sector(r["symbol"])) for r in first}
            keys = {n: self.ins["index"][n] for n in set(names.values()) if n in self.ins["index"]}
            iq = self.ux.quotes(list(keys.values())) if keys else {}
            moves = {n: (iq[k]["last_price"] / iq[k]["ohlc"]["open"] - 1) * 100 for n, k in keys.items()
                     if k in iq and (iq[k].get("ohlc") or {}).get("open")}
            sector_move = {s: moves[n] for s, n in names.items() if n in moves}
        rows = screen.shortlist(quotes, base, core, fresh, now, top=60, preopen=preopen, sector_move=sector_move)
        rows = [r for r in rows if self._fundamentals_ok(r["symbol"])][:LIST_SIZE]
        self.state["list"] = {"at": f"{now:%H:%M}", "rows": rows}
        self._journal("list", at=f"{now:%H:%M}", rows=[{k: r[k] for k in ("symbol", "score", "why")} for r in rows])
        self._save()
        return rows

    def set_watchlist(self, picks):
        """The AI's picks from the latest list: {symbol: one-line reason}. Replaces the watchlist; open positions
        are managed whatever it holds."""
        listed = {r["symbol"]: r for r in (self.state.get("list") or {}).get("rows", [])}
        picks = {str(s).upper(): (r or "").strip() for s, r in (picks or {}).items()}
        bad = [s for s in picks if s not in listed]
        if bad or not picks or len(picks) > LIST_SIZE or not all(picks.values()):
            return {"status": "refused", "reason": "pick 1-20 stocks from the latest build_list, each with a reason"
                    + (f"; not on the list: {', '.join(bad)}" if bad else "")}
        at = f"{self.now():%H:%M}"
        self.state["watchlist"] = {s: {"reason": r[:200], "why": listed[s]["why"], "at": at} for s, r in picks.items()}
        self._journal("watchlist", at=at, picks=self.state["watchlist"])
        self._save()
        return {"status": "ok", "watchlist": list(picks)}

    def scan_setups(self):
        """The core setups on the watchlist's last finished 5-minute bar. Returns new signals with the exit rule
        the shadows chose for that setup; each must be taken or vetoed before the next 5-minute close."""
        self.monitor_once()
        now = self.now()
        edge = now.replace(second=0, microsecond=0) - timedelta(minutes=now.minute % 5)  # the last bar's end
        out = []
        for sym in self.state["watchlist"]:
            if sym in self.state["positions"] or sym in self.state["traded"]:
                continue  # one trade per stock a day, as in the shadows
            key = self._key(sym)
            one = [c for c in self.ux.intraday_candles(key, 1) or [] if c["ts"][:16] < f"{edge:%Y-%m-%dT%H:%M}"]
            if not one:
                continue
            c = si.build_context(sym, key, one, self._daily_candles(sym))
            i = len(c.five) - 1
            if c.end[i] != f"{edge:%Y-%m-%dT%H:%M}":
                continue  # the last bar isn't finished (or a minute is missing)
            for e in CORE_ENTRIES:
                sig = si.signal_at(c, i, si.ENTRIES[e])
                mark = f"{sym}-{e}-{c.end[i][11:16]}"
                if not sig or mark in self.state["signalled"]:
                    continue
                rule = self.exit_choice.get(e) or exits.DEFAULT
                sid = f"{sym}-{e}-{now:%H%M%S}"
                s = {"signal_id": sid, "symbol": sym, "side": sig.side, "entry_rule": e,
                     "setup": si.setup_name(e, sig.side), "entry": round(c.close[i], 2), "stop": sig.stop,
                     "exit_rule": rule, "bar_end": c.end[i][11:16], "at": now.isoformat(timespec="seconds"),
                     "watch_reason": self.state["watchlist"][sym]["reason"],
                     "lessons": lessons.for_setup(self.lessons, si.setup_name(e, sig.side))}
                self.state["signals"][sid] = s
                self.state["signalled"].append(mark)
                # A "review" event, so a vetoed signal is replayed at 16:10 and shows in the review log like any
                # skipped trade; a taken one fills under the same review_id.
                self._journal("review", review_id=sid, key=key, target=round(s["entry"] + 2 * (s["entry"] - s["stop"]), 2),
                              council=None, source="signal", **{k: v for k, v in s.items() if k != "signal_id"})
                out.append(s)
        self._save()
        return out

    def take_signal(self, signal_id, why):
        """Place a signal: the risk gate sizes it from the signal's stop (0.5% risk), then it fills like any trade."""
        s = self.state["signals"].pop(signal_id, None)
        if not s:
            return {"status": "unknown signal"}
        if (self.now() - datetime.fromisoformat(s["at"])).total_seconds() > SIGNAL_EXPIRY_MIN * 60:
            self._journal("expired", review_id=signal_id)
            self._save()
            return {"status": "expired", "reason": "a signal is good only until the next 5-minute close"}
        sym, side, entry, stop = s["symbol"], s["side"], s["entry"], s["stop"]
        key = self._key(sym)
        quote = self.ux.quotes([key])[key]
        packet = self.get_facts(sym, quote=quote)
        # shortcut: the floor is worked out for a long at the live price; a short's costs are within a few %.
        stop = risk.floor_stop(entry, stop, side, (packet.get("costs") or {}).get("min_stop_pct"))
        if stop != s["stop"]:
            self._journal("stop_floor", review_id=signal_id, symbol=sym, signal_stop=s["stop"], stop=stop,
                          min_stop_pct=packet["costs"]["min_stop_pct"])
        gate_target = round(entry + 2 * (entry - stop), 2)  # the gate prices costs and reward on a 2R exit
        g = self._gate(sym, side, entry, stop, gate_target, quote, stale=packet["time"] is None)
        if not g.allowed:
            self._journal("blocked_by_risk_gate", signal_id=signal_id, symbol=sym, side=side, setup=s["setup"],
                          reason=g.reason)
            self._save()
            return {"status": "blocked", "reason": g.reason}
        rid = signal_id
        self.state["reviews"][rid] = dict(symbol=sym, side=side, setup=s["setup"], entry=entry, stop=stop,
                                          target=gate_target, key=key, sector=self._sector(sym), qty=g.qty,
                                          risk_rs=g.risk_rs, rr=g.rr, at=self.now().isoformat(timespec="seconds"),
                                          facts=packet, pros=f"{s['entry_rule']} signal; watchlist: {s['watch_reason']}",
                                          cons="", agent_yes_pct=None,
                                          invalid_if=f"exit rule {s['exit_rule']}: {exits.NAMES[s['exit_rule']]}",
                                          council=None, exit_rule=s["exit_rule"],
                                          timeline={"reviewed_at": self.now().isoformat(timespec="seconds")})
        out = self.place_trade(rid, why)
        if out.get("status") == "placed":
            p = self.state["positions"][sym]
            p.update(entry_rule=s["entry_rule"], signal_id=signal_id)  # the exit plan was set at the fill
            self.state["traded"].append(sym)
            self._journal("exit_plan", symbol=sym, signal_id=signal_id, exit_rule=s["exit_rule"], target=p["target"])
            self._save()
        return dict(out, exit_rule=s["exit_rule"])

    def veto_signal(self, signal_id, fact):
        """Pass on a signal. The reason must name a fact from the tools (news, a filing, a level, the tape)."""
        fact = (fact or "").strip()
        if len(fact) < 8:
            return {"status": "refused", "reason": "a veto must name the fact behind it"}
        s = self.state["signals"].pop(signal_id, None)
        if not s:
            return {"status": "unknown signal"}
        self._journal("skipped", review_id=signal_id, symbol=s["symbol"], setup=s["setup"], why=fact[:300], veto=True)
        self._save()
        return {"status": "vetoed"}

    def _baseline(self):
        """Average volume and turnover of the Nifty 500, from daily candles, built once a day (about 500 calls)."""
        key = f"baseline/{self._day()}.json"
        base = storage.get_json(key, store=self.store)
        if base is None:
            base = {}
            for sym in self.members:
                if sym in self.ins["eq"]:
                    try:
                        base[sym] = universe.baseline_row(self._daily_candles(sym))
                    except (RuntimeError, upstox.UpstoxError) as err:
                        log.warning("baseline for %s failed: %s", sym, err)
            storage.put_json(key, base, store=self.store)
        return base

    # ---- decisions -----------------------------------------------------------------------------------------------
    def _round_trip(self, key, qty, side, entry, exit_price):
        first = self.charges(key, qty, POOL, side, entry)
        second = self.charges(key, qty, POOL, "SELL" if side == "BUY" else "BUY", exit_price)
        return None if first is None or second is None else first + second

    def _gate(self, symbol, side, entry, stop, target, quote, stale):
        """The risk gate with today's flags: the screen's guardrails (for a stock the AI names itself), the
        circuit breaker and stale prices. Run at review and again just before placing."""
        key, now = self._key(symbol), self.now()
        tradable = bool(screen.shortlist({symbol: quote}, self._baseline(), set(self.members), {symbol}, now))
        peak = self.state.setdefault("peak_balance", self.state["balance"])
        breaker = self.state["balance"] < peak * (1 - BREAKER_PCT / 100)
        return risk.gate(self.state, symbol=symbol, side=side, entry=entry, stop=stop, target=target,
                         sector=self._sector(symbol), now=now,
                         round_trip_charges=lambda q: self._round_trip(key, q, side, entry, target),
                         tradable=tradable, breaker_on=breaker, data_stale=stale, half_spread=_half_spread(quote))

    def review_trade(self, symbol, side, setup, entry, stop, target, pros, cons, agent_yes_pct, invalid_if):
        key, side = self._key(symbol), side.upper()
        started = self.now()
        seen = dict(self._looked.get(symbol) or {})  # the AI's own look, before the facts are fetched again here
        sector = self._sector(symbol)
        quote = self.ux.quotes([key])[key]
        packet = self.get_facts(symbol, quote=quote)
        now = self.now()
        last = packet["time"]
        stale = last is None or (now.hour * 60 + now.minute) - (int(last[:2]) * 60 + int(last[3:])) > STALE_MIN
        g = self._gate(symbol, side, entry, stop, target, quote, stale)
        if not g.allowed:
            self._journal("blocked_by_risk_gate", symbol=symbol, side=side, setup=setup, reason=g.reason)
            return {"allowed": False, "reason": g.reason}
        case = {"symbol": symbol, "side": side, "setup": setup, "entry": entry, "stop": stop, "target": target,
                "gate": {"qty": g.qty, "risk_rs": g.risk_rs, "rr": g.rr}, "facts": packet}
        break_even = round(100 * (1 + g.cost_r) / (1 + min(g.rr, BAR_RR_CAP)), 1)
        bar = {"cost_r": g.cost_r, "break_even_pct": break_even, "take_from_pct": round(break_even + TAKE_MARGIN_PTS, 1)}
        c0 = self.now()
        verdict = self.council_fn(case, self.track)  # members see facts and numbers only, not the AI's reasons
        council_s = verdict.get("seconds") if isinstance(verdict, dict) else None
        timeline = {"first_look": (seen.get("start") or started).isoformat(timespec="seconds"),
                    "facts_s": seen.get("facts_s"),
                    "ai_decide_s": _secs(seen["end"], started) if seen.get("end") else None,
                    "council_s": council_s if council_s is not None else _secs(c0, self.now()),
                    "reviewed_at": self.now().isoformat(timespec="seconds")}
        rid = f"{symbol}-{self.now():%H%M%S}"
        self.state["reviews"][rid] = dict(case, key=key, sector=sector, qty=g.qty, risk_rs=g.risk_rs, rr=g.rr,
                                          at=now.isoformat(timespec="seconds"),
                                          pros=pros, cons=cons, agent_yes_pct=agent_yes_pct, invalid_if=invalid_if,
                                          council=verdict, timeline=timeline, **bar)
        self._journal("review", review_id=rid, **{k: v for k, v in self.state["reviews"][rid].items()})
        self._save()
        return {"allowed": True, "review_id": rid, "qty": g.qty, "risk_rs": g.risk_rs, "rr": g.rr, "council": verdict,
                **bar}

    def _await_owner(self, rid, wait_sec):
        """Human mode: YES/NO buttons; no answer in time means no trade."""
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            self.handle_updates(wait=min(5, max(0, int(deadline - time.monotonic()))))
            if rid in self._answers:
                return self._answers.pop(rid)
        return None

    def place_trade(self, review_id, why, approval_wait_sec=APPROVAL_WAIT_SEC):
        r = self.state["reviews"].pop(review_id, None)  # a review can be placed once
        if not r:
            return {"status": "unknown review"}
        self._save()
        if (self.now() - datetime.fromisoformat(r["at"])).total_seconds() > REVIEW_EXPIRY_MIN * 60:
            self._journal("expired", review_id=review_id)
            return {"status": "expired", "reason": f"reviewed more than {REVIEW_EXPIRY_MIN} minutes ago; review again"}
        args = dict(side=r["side"], symbol=r["symbol"], setup=r["setup"], qty=r["qty"], entry=r["entry"],
                    target=r["target"], stop=r["stop"], risk_rs=r["risk_rs"], rr=r["rr"], pros=r["pros"],
                    cons=r["cons"], council=r["council"], link=self._link(r["symbol"]))
        timeline = dict(r.get("timeline") or {})
        placed_at = self.now()
        if timeline.get("reviewed_at"):
            timeline["placing_s"] = _secs(datetime.fromisoformat(timeline["reviewed_at"]), placed_at)
        timeline.update(approval="auto", approval_s=0)
        decision = "placed by the AI"
        if not self.state["auto"]:
            mid = self.tg.send(messages.proposal(decision="waiting for your YES (3 min)", **args),
                               buttons=[[("✅ YES", f"yes:{review_id}"), ("❌ NO", f"no:{review_id}")]])
            answer = self._await_owner(review_id, approval_wait_sec)
            timeline.update(approval=answer or "expired", approval_s=_secs(placed_at, self.now()))
            if answer != "yes":
                self.tg.edit(mid, messages.proposal(decision="not placed (no YES)", **args))
                self._journal("not_approved", review_id=review_id, answer=answer, timeline=timeline)
                return {"status": "not approved"}
            decision = "placed (you said YES)"
        quote = self.ux.quotes([r["key"]])[r["key"]]
        live = quote["last_price"]
        stop_hit = live <= r["stop"] if r["side"] == "BUY" else live >= r["stop"]
        if abs(live / r["entry"] - 1) * 100 > ENTRY_TOLERANCE_PCT or stop_hit:
            self._journal("missed", review_id=review_id, live=live)
            return {"status": "missed", "live": live}
        traded = quote.get("last_trade_time")
        stale = bool(traded) and (self.now() - datetime.fromtimestamp(int(traded) / 1000, IST).replace(tzinfo=None)
                                  ).total_seconds() > STALE_MIN * 60
        g = self._gate(r["symbol"], r["side"], r["entry"], r["stop"], r["target"], quote, stale)  # limits may have changed
        if not g.allowed:
            self._journal("blocked_by_risk_gate", review_id=review_id, symbol=r["symbol"], reason=g.reason, at="place")
            return {"status": "blocked", "reason": g.reason}
        r["qty"] = min(r["qty"], g.qty)
        args["qty"] = r["qty"]
        # The order fills at the next 1-minute bar's open, never at the price that triggered the decision, plus
        # half the bid/ask spread seen at the decision and the usual slippage (LinkedIn review, 2 Dec).
        decided_at, half = self.now(), _half_spread(quote)
        bar_open, basis = self._next_bar_open(r["key"])
        if abs(bar_open / r["entry"] - 1) * 100 > ENTRY_TOLERANCE_PCT or \
                (bar_open <= r["stop"] if r["side"] == "BUY" else bar_open >= r["stop"]):
            self._journal("missed", review_id=review_id, live=bar_open, reason=f"{basis} too far from the entry")
            return {"status": "missed", "live": bar_open}
        fill = ledger.slip(bar_open + (half if r["side"] == "BUY" else -half), r["side"])
        charges = self.charges(r["key"], r["qty"], POOL, r["side"], fill)
        if charges is None:
            self._journal("missed", review_id=review_id, reason="charges unavailable")
            return {"status": "charges unavailable"}
        ledger.open_position(self.state, r["symbol"], r["side"], r["qty"], fill, r["stop"], r["target"], r["sector"],
                             charges=charges, now=self.now())
        msg = dict(args, entry=fill)
        if r.get("exit_rule"):  # a signal: its exit rule sets the target from the fill (12 Dec rules)
            plan = exits.new_position_fields(r["side"], fill, r["stop"], r["exit_rule"])
            self.state["positions"][r["symbol"]].update({k: v for k, v in plan.items() if k != "side"})
            msg.update(target=plan["target"], risk_rs=round(plan["first_risk"] * r["qty"], 2),
                       rr=exits.TARGET_R.get(r["exit_rule"]), exit_note=exits.NAMES[r["exit_rule"]])
        # The review is used up; keep its reasons for the "Full reasons" button (before 13 Dec it found nothing).
        self.state["reasons"][review_id] = {k: r.get(k) for k in ("symbol", "setup", "pros", "cons", "invalid_if", "council")}
        mid = self.tg.send(messages.proposal(decision=decision, **msg),
                           buttons=[[("👍", f"rate:{review_id}:up"), ("👎", f"rate:{review_id}:down")],
                                    [("EXIT", f"exit:{r['symbol']}"), ("ℹ️ Full reasons", f"info:{review_id}")]])
        timeline.update(filled_at=self.now().isoformat(timespec="seconds"),
                        fill_s=_secs(placed_at, self.now()) - (timeline["approval_s"] or 0),
                        # What entering late cost, as a share of the risk reviewed (entry to the first stop):
                        # 0.5 means the fill used up half the risk before the trade could move. Same sign for shorts.
                        fill_cost_r=round((fill - r["entry"]) / (r["entry"] - r["stop"]), 3))
        self.state["positions"][r["symbol"]].update(setup=r["setup"], review_id=review_id, msg_id=mid,
                                                    key=r["key"], invalid_if=r["invalid_if"], timeline=timeline)
        self.state["msg_index"][str(mid)] = [review_id, self.now().isoformat(timespec="seconds")]
        self._journal("fill", review_id=review_id, symbol=r["symbol"], side=r["side"], qty=r["qty"], price=fill,
                      at=self.now().isoformat(timespec="seconds"),
                      decided_at=decided_at.replace(tzinfo=IST).isoformat(timespec="seconds"), decided_price=live,
                      fill_basis=basis, half_spread=half,
                      charges_rs=charges, why=why, facts=r["facts"], council=r["council"], pros=r["pros"],
                      cons=r["cons"], agent_yes_pct=r["agent_yes_pct"], timeline=timeline)
        self._save()
        return {"status": "placed", "fill": fill, "qty": r["qty"], "charges_rs": charges}

    def _next_bar_open(self, key):
        """(price, basis): the open of the 1-minute bar after the decision, which is what an order sent now would
        get. Waits for that bar to start, and if Upstox doesn't show it yet, until it has finished; else the live quote."""
        now = self.now()
        bar = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
        self.sleep((bar - now).total_seconds() + 2)
        for attempt in range(2):  # Upstox can publish a bar only once it has finished (3 Dec 2026): look again then
            if attempt:
                self.sleep(60)
            for c in reversed(self.ux.intraday_candles(key, 1) or []):
                if c["ts"][11:16] == f"{bar:%H:%M}":
                    return c["open"], "next 1-minute bar's open"
        return self.ux.quotes([key])[key]["last_price"], "live quote (the next bar wasn't out yet)"

    def note_pass(self, symbol, reason):
        """The AI studied a stock and chose not to propose it: one journal line with its reason and time spent."""
        symbol, reason = symbol.upper(), (reason or "").strip()
        if not reason:
            return {"status": "refused", "reason": "say why you passed"}
        seen = self._looked.get(symbol) or {}
        self._journal("pass", symbol=symbol, reason=reason[:300], at=self.now().isoformat(timespec="seconds"),
                      ai_spent_s=_secs(seen["start"], self.now()) if seen.get("start") else None)
        return {"status": "noted"}

    def skip_trade(self, review_id, why):
        r = self.state["reviews"].pop(review_id, None)
        self._journal("skipped", review_id=review_id, symbol=(r or {}).get("symbol"), why=why)
        self._save()
        return {"status": "skipped"}

    def adjust_stop(self, symbol, new_stop, why):
        self.monitor_once()  # finished minutes are judged against the stop that was in force then
        if symbol not in self.state["positions"]:
            return {"ok": False, "reason": f"{symbol} is no longer open (its stop was hit or it was closed)"}
        try:
            ledger.move_stop(self.state, symbol, new_stop)
        except risk.RuleBroken as err:
            return {"ok": False, "reason": str(err)}
        p = self.state["positions"][symbol]
        # The new stop applies from the next minute on; earlier minutes are never judged against it.
        p["checked_until"] = self.now().strftime("%Y-%m-%dT%H:%M")
        self._journal("stop_moved", symbol=symbol, stop=new_stop, why=why)
        self.tg.send(f"🛑 {symbol} stop now {messages.inr(new_stop)} · {why}", reply_to=p.get("msg_id"))
        self._save()
        return {"ok": True, "stop": new_stop}

    def exit_position(self, symbol, why, reason="ai_exit", price=None):
        p = self.state["positions"].get(symbol)
        if not p:
            return {"ok": False, "reason": f"not holding {symbol}"}
        key = p.get("key") or self._key(symbol)
        live = price if price is not None else self.ux.quotes([key])[key]["last_price"]
        side = "SELL" if p["side"] == "BUY" else "BUY"
        fill = ledger.slip(live, side)
        charges = self.charges(key, p["qty"], POOL, side, fill)  # an exit is never blocked by missing charges
        net = ledger.close_position(self.state, symbol, fill, charges=charges or 0.0, now=self.now(), reason=reason)
        self.state["peak_balance"] = max(self.state.get("peak_balance", self.state["balance"]), self.state["balance"])
        reached = p.get("target") is not None and ((fill >= p["target"]) if p["side"] == "BUY" else (fill <= p["target"]))
        self.track.append({"setup": p.get("setup"), "won": net > 0, "target": reached, "day": self._day()})
        storage.put_json(TRACK_KEY, self.track, store=self.store)
        timeline = dict(p.get("timeline") or {})
        now = self.now()
        if timeline.get("filled_at"):
            timeline["hold_min"] = round(_secs(datetime.fromisoformat(timeline["filled_at"]), now) / 60, 1)
        if timeline.get("first_look"):
            timeline["total_min"] = round(_secs(datetime.fromisoformat(timeline["first_look"]), now) / 60, 1)
        self._journal("exit", symbol=symbol, qty=p["qty"], price=fill, net_rs=net, reason=reason, why=why,
                      at=now.isoformat(timespec="seconds"),
                      charges_rs=charges, charges_pending=charges is None, review_id=p.get("review_id"),
                      timeline=timeline)
        self.tg.send(messages.exit_note(symbol, p["qty"], fill, net, why or reason, link=self._link(symbol)),
                     reply_to=p.get("msg_id"))
        self._save()
        return {"ok": True, "net_rs": net, "fill": fill}

    # ---- guarding ---------------------------------------------------------------------------------------------
    def monitor_once(self):
        """Fire stops on the latest 1-minute candle; square everything off from 15:15."""
        now = self.now()
        if self._beat is None or (now - self._beat).total_seconds() >= HEARTBEAT_EVERY_MIN * 60:
            storage.put_json(HEARTBEAT_KEY, {"at": now.isoformat(timespec="seconds")}, store=self.store)
            self._beat = now
        if (now.hour, now.minute) >= SQUARE_OFF:
            for sym in list(self.state["positions"]):
                self.exit_position(sym, why="15:15 square-off", reason="square_off")
            return
        minute = now.strftime("%Y-%m-%dT%H:%M")
        for sym, p in list(self.state["positions"].items()):
            done = p.get("checked_until") or p["opened_at"][:16]  # the fill's own minute is never counted
            candles = self.ux.intraday_candles(p.get("key") or self._key(sym), 1)
            vwap = {}
            if p.get("exit_rule") == "X7" and candles:
                ctx = si.build_context(sym, p.get("key"), [c for c in candles if c["ts"][:16] < minute], [])
                vwap = {e[11:16]: v for e, v in zip(ctx.end, ctx.vwap)}
            for c in candles:
                ts = c["ts"][:16]
                if ts <= done:
                    continue
                if p.get("exit_rule") and ts < minute:  # code runs the setup's exit rule on finished minutes
                    if p.get("exit_next"):
                        self.exit_position(sym, why=f"exit rule {p['exit_rule']}: {p['exit_next']}",
                                           reason=p["exit_next"], price=c["open"])
                        break
                    out = exits.step(p, c, vwap.get(exits.bar_end(c) or ""))
                    if out:
                        self.exit_position(sym, why=f"exit rule {p['exit_rule']}: {out[1]}", reason=out[1], price=out[2])
                        break
                    p["checked_until"] = ts
                    continue
                if p["side"] == "BUY" and c["low"] <= p["stop"]:
                    self.exit_position(sym, why="stop hit", reason="stop", price=min(p["stop"], c["open"]))
                    break
                if p["side"] == "SELL" and c["high"] >= p["stop"]:
                    self.exit_position(sym, why="stop hit", reason="stop", price=max(p["stop"], c["open"]))
                    break
                if ts < minute:  # a finished minute; the one still forming is checked again next time
                    p["checked_until"] = ts
        if self.state["positions"]:
            self._save()  # so the next session starts checking where this one stopped

    def handle_updates(self, wait=0):
        updates, self.state["tg_offset"] = self.tg.poll(self.state["tg_offset"], wait=wait)
        for u in updates:
            if u["kind"] == "command":
                self._command(u["text"])
            elif u["kind"] == "button":
                self._button(u)
            elif u["kind"] == "reaction" and u.get("emoji") in ("👍", "👎"):
                v = self.state["msg_index"].get(str(u["message_id"]))
                rid, sent = ([v, None] if isinstance(v, str) else v) if v else [None, None]  # str: saved before 16 Dec
                if rid and not (sent and self._vote_closed(datetime.fromisoformat(sent))):
                    self._journal("rating", review_id=rid, rating="up" if u["emoji"] == "👍" else "down", via="reaction")
        if updates:
            self._save()
        return len(updates)

    def _command(self, text):
        cmd, *rest = text.split()
        cmd = cmd.lower().split("@")[0]
        if cmd in ("/pause", "/stop"):
            self.state["paused" if cmd == "/pause" else "stopped"] = True
            self.tg.send("⏸ No new entries until /resume. Open positions are still managed.")
        elif cmd == "/resume":  # also resets the circuit breaker's peak to today's balance
            self.state.update(paused=False, stopped=False, peak_balance=self.state["balance"])
            self.tg.send("▶️ New entries allowed again.")
        elif cmd == "/auto" and rest:
            self.state["auto"] = rest[0].lower() == "on"
            self.tg.send("Auto mode " + ("ON: the AI places trades itself." if self.state["auto"] else
                                         "OFF: each trade waits for your YES."))
        elif cmd in ("/ledger", "/balance", "/status"):
            self.tg.send(messages.ledger(self.state))
        elif cmd == "/exit" and rest:
            self.exit_position(rest[0].upper(), why="you asked", reason="owner_exit")
        elif cmd == "/lessons":
            self.tg.send(lessons.listing(self.store, self.now().date()))
        elif cmd == "/drop" and rest:
            self.tg.send(lessons.drop(rest[0], self.store))
        else:  # /help, /start, or anything unknown
            self.tg.send(telegram.help_text())

    def _vote_closed(self, sent):
        return self.now() - sent > timedelta(hours=VOTE_HOURS)

    def _button(self, u):
        kind, _, rest = u["data"].partition(":")
        if kind == "rate":
            rid, _, rating = rest.rpartition(":")
            if u.get("sent") and self._vote_closed(datetime.fromtimestamp(u["sent"], IST).replace(tzinfo=None)):
                self.tg.answer_button(u["id"], f"Voting closed: it is open for {VOTE_HOURS} hours after the trade")
                return
            self._journal("rating", review_id=rid, rating=rating, via="button")
            self.tg.answer_button(u["id"], ("👍" if rating == "up" else "👎") + " saved")
            if u.get("message_id") and u.get("buttons"):  # mark the choice on the message; tapping again changes it
                mark = {"up": "👍", "down": "👎"}
                self.tg.set_buttons(u["message_id"], [[(("✅ " if d == u["data"] else "") + mark[d.rpartition(":")[2]], d)
                                                       if (d or "").startswith(f"rate:{rid}:") else (t, d) for t, d in row]
                                                      for row in u["buttons"]])
            return
        self.tg.answer_button(u["id"])
        if kind == "exit":
            self.exit_position(rest, why="you asked", reason="owner_exit")
        elif kind in ("yes", "no"):
            self._answers[rest] = kind
        elif kind == "info":
            r = self.state["reviews"].get(rest) or self.state["reasons"].get(rest)
            if r:
                members = (r.get("council") or {}).get("members") or {}
                self.tg.send("\n".join([f"ℹ️ {r['symbol']} {r['setup']}", f"➕ {r['pros']}"] +
                                       ([f"➖ {r['cons']}"] if r.get("cons") else []) +
                                       [f"Exit: {r['invalid_if']}" if not members else f"Exit early if: {r['invalid_if']}"] +
                                       [f"{n}: {m.get('yes_pct', '-')} {m.get('why', m.get('error', ''))}"
                                        for n, m in members.items()]))

    def wait_for_next_candle(self):
        """Until 3 s after the next 5-minute candle closes: answer Telegram, check stops every minute."""
        now = self.now()
        return self.wait_until(now.replace(second=0, microsecond=0) + timedelta(minutes=5 - now.minute % 5, seconds=3))

    def wait_until(self, nxt):
        """Answer Telegram and check stops every minute until the time `nxt` (IST, no time zone)."""
        last_check = None
        while self.now() < nxt:
            if last_check is None or (self.now() - last_check).total_seconds() >= 60:
                self.monitor_once()
                last_check = self.now()
            left = (nxt - self.now()).total_seconds()
            if self.handle_updates(wait=int(max(0, min(25, left)))) == 0 and left > 0:
                self.sleep(min(1, left))
        self.monitor_once()  # once more at the end, so the 15:15 square-off can't fall between checks
        return ledger_view(self.state)

    def report(self):
        if (self.now().hour, self.now().minute) < SQUARE_OFF:  # called early (14 Dec): keep answering Telegram
            self.wait_until(self.now().replace(hour=SQUARE_OFF[0], minute=SQUARE_OFF[1], second=0, microsecond=0))
        self.monitor_once()  # nothing intraday stays open overnight
        events = journal.read(self._day(), base_dir=self.data_dir)
        exits = [e for e in events if e["event"] == "exit" and e.get("pool") == POOL]
        ok = ledger.reconciles(self.state, events)
        wins = sum(1 for e in exits if e["net_rs"] > 0)
        text = (f"📒 Day report · {len(exits)} trades · {wins} won · {messages.inr(self.state['realized_today'], sign=True)}"
                f" after charges\nBalance {messages.inr(self.state['balance'])} · ledger and journal "
                + ("agree ✅" if ok else "DISAGREE ⚠️"))
        self.tg.send(text)
        self._journal("report", trades=len(exits), net_rs=self.state["realized_today"], reconciled=ok)
        self._save()
        return {"trades": len(exits), "net_rs": self.state["realized_today"], "reconciled": ok}


def _half_spread(quote):
    """Half the gap between the best bid and ask (0 when either side is missing): a buy pays it, a sell gives it up."""
    d = quote.get("depth") or {}
    bid, ask = ((d.get("buy") or [{}])[0].get("price") or 0), ((d.get("sell") or [{}])[0].get("price") or 0)
    return round((ask - bid) / 2, 4) if bid and ask and ask >= bid else 0.0


def _secs(a, b):
    return round((b - a).total_seconds(), 1)


def setup_name(text):
    """The playbook's name for a setup, matched ignoring case and spaces at the ends; None if it isn't one."""
    return next((n for n in SETUPS if n.lower() == (text or "").strip().lower()), None)


def heartbeat_age_min(store, now):
    """Whole minutes since a session last said it was alive, or None if none ever did."""
    beat = storage.get_json(HEARTBEAT_KEY, store=store)
    if not beat:
        return None
    return int((now - datetime.fromisoformat(beat["at"])).total_seconds() // 60)


def ledger_view(state):
    return {"balance": state["balance"], "realized_today": state["realized_today"],
            "trades_today": state["trades_today"], "risk_pct": state["day_risk_pct"],
            "open": {s: {k: p[k] for k in ("side", "qty", "fill_price", "stop", "target")}
                     for s, p in state["positions"].items()},
            "paused": state["paused"] or state["stopped"], "auto": state.get("auto", True)}

"""Replay rehearsal (T2): a real past day, minute by minute, through the real intraday engine, without Claude.

  python scripts/replay.py record 2026-11-27   in GitHub (state bucket and Upstox): saves the day's prices to
                                               tests/fixtures/replay-<day>.json.gz
  python scripts/replay.py run 2026-11-27      the replay and its report; no network, nothing real touched

The stand-in for the AI replays that day's real AI reviews (their time, side and stop; target 2R), or, on a day
without them, the day's best intraday shadow's first trades. They go through review_trade and place_trade. When the
risk gate blocks a stop as too tight for the costs, the stand-in tries once more with the stop 1% away, as the AI
would; both tries are in the report. Around the engine, everything is a stand-in:
recorded 1-minute prices (a quote is the last finished minute), a clock that moves only when the engine waits,
Telegram kept in a list, a council that says 60% yes, and Upstox's intraday charge formula worked out here
(shortcut: the real charges come from Upstox's API, which needs the network; upgrade if the replay starts checking
rupee charges exactly).

Checks, each pass or fail in the report (tests/test_replay.py runs them in CI):
  trades       at least one trade was filled and closed (so the other checks are not passing on nothing)
  proposals    every proposal went through the risk gate and was journaled
  stops        every stop exit happened in a minute whose price touched the stop, at the stop or worse
  square_off   nothing was open after 15:10, and every exit was by 15:11
  ledger       the ledger and the journal agree to the rupee
  guardian     a session that "dies" at 11:00 leaves its positions to the AWS guardian, which closes them at 15:12
"""
import gzip
import json
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import journal, storage, upstox  # noqa: E402
from lambdas import guardian  # noqa: E402
from trader import engine, universe  # noqa: E402

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
TRADES = 6  # the shadow's first trades of the day


def charges(key, qty, pool, side, price):
    """Upstox intraday charges for one order: brokerage ₹20 or 0.1% (the lower), STT 0.025% on the sell, exchange
    and SEBI fees, stamp duty on the buy, GST on brokerage and fees."""
    t = qty * price
    brokerage, fees = min(20.0, 0.001 * t), 0.0000297 * t + 0.000001 * t
    return round(brokerage + fees + 0.18 * (brokerage + fees) + (0.00025 * t if side == "SELL" else 0.00003 * t), 2)


def fixture_path(day):
    return FIXTURES / f"replay-{day}.json.gz"


# ---- record (once, in GitHub) ------------------------------------------------------------------------------------
def _best_variant(variants):
    """The shadow with the most R that day (at least 3 trades)."""
    def r(t):
        sign = 1 if t["side"] == "BUY" else -1
        return (t["exit"] - t["entry"]) * sign / t["risk_per_share"] if t.get("risk_per_share") else 0
    scored = {n: sum(r(t) for t in v.get("trades") or []) for n, v in variants.items() if len(v.get("trades") or []) >= 3}
    return max(scored, key=scored.get) if scored else None


def _ai_reviews(day, store):
    """The real AI's reviews (and the ones the gate blocked) that day, as plan entries."""
    with tempfile.TemporaryDirectory() as folder:
        journal.restore(day, base_dir=folder, mirror=store)
        events = journal.read(day, base_dir=folder)
    out = []
    for e in events:
        if e["event"] in ("review", "blocked_by_risk_gate") and e.get("symbol") and e.get("entry") and e.get("stop"):
            at = e.get("at") or e.get("written_at")
            out.append({"symbol": e["symbol"], "side": e["side"], "entry_time": f"{day}T{str(at)[11:16]}",
                        "risk_per_share": round(abs(e["entry"] - e["stop"]), 2)})
    return out


def record(day, store, ux=upstox):
    trades, name = _ai_reviews(day, store), "AI"
    if len(trades) < 2:
        variants = (storage.get_json(f"shadows/intraday/{day}.json", store=store) or {}).get("variants") or {}
        name = _best_variant(variants)
        if not name:
            raise SystemExit(f"no AI reviews and no shadow with 3 or more trades on {day}")
        trades = variants[name]["trades"]
    trades = sorted(trades, key=lambda t: t["entry_time"])[:TRADES]
    ins = ux.instruments()
    members = universe.parse_members((store.get("universe/nifty500.csv") or b"").decode("utf-8"))
    d = date.fromisoformat(day)
    out = {"day": day, "variant": name, "trades": trades, "stocks": {}, "index": {}}
    for sym in sorted({t["symbol"] for t in trades}):
        key = ins["eq"][sym]["key"]
        daily = ux.historical_candles(key, "days", 1, d - timedelta(days=400), d - timedelta(days=1))
        prev = date.fromisoformat(daily[-1]["ts"][:10])
        out["stocks"][sym] = {"key": key, "isin": ins["eq"][sym].get("isin"),
                              "industry": (members.get(sym) or {}).get("industry", "Other"), "daily": daily,
                              "prev_1m": ux.historical_candles(key, "minutes", 1, prev, prev),
                              "day_1m": ux.historical_candles(key, "minutes", 1, d, d)}
    for idx in ("Nifty 50", "India VIX"):
        out["index"][idx] = {"key": ins["index"][idx], "day_1m": ux.historical_candles(ins["index"][idx], "minutes", 1, d, d)}
    FIXTURES.mkdir(exist_ok=True)
    fixture_path(day).write_bytes(gzip.compress(json.dumps(out, separators=(",", ":")).encode()))
    return out


# ---- replay (offline) --------------------------------------------------------------------------------------------
class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += timedelta(seconds=seconds)


def _minute(c):
    return c["ts"][11:16]


class ReplayUx:
    """Upstox, as it looked at the clock's time on the recorded day."""

    def __init__(self, data, clock):
        self.data, self.clock = data, clock
        self.by_key = {s["key"]: s for s in data["stocks"].values()}
        self.idx = {v["key"]: v for v in data["index"].values()}

    def _seen(self, key):
        """Finished 1-minute candles (a candle is finished once its minute has passed)."""
        rows = (self.by_key.get(key) or self.idx.get(key) or {}).get("day_1m") or []
        now = self.clock().strftime("%H:%M")
        return sorted((c for c in rows if _minute(c) < now), key=lambda c: c["ts"])

    def instruments(self):
        return {"eq": {s: {"key": v["key"], "isin": v.get("isin")} for s, v in self.data["stocks"].items()},
                "index": {n: v["key"] for n, v in self.data["index"].items()}}

    def quotes(self, keys):
        out = {}
        for k in keys:
            seen = self._seen(k)
            if not seen:
                continue
            s = self.by_key.get(k) or {}
            prev = (s.get("daily") or [{}])[-1].get("close", seen[0]["open"])
            last = seen[-1]["close"]
            vol = sum(c.get("volume") or 0 for c in seen)
            vwap = sum(c["close"] * (c.get("volume") or 0) for c in seen) / vol if vol else last
            at = datetime.fromisoformat(seen[-1]["ts"]) + timedelta(minutes=1)
            out[k] = {"instrument_token": k, "last_price": last, "net_change": round(last - prev, 2),
                      "ohlc": {"open": seen[0]["open"], "high": max(c["high"] for c in seen),
                               "low": min(c["low"] for c in seen), "close": prev},
                      "volume": vol, "average_price": round(vwap, 2), "last_trade_time": str(int(at.timestamp() * 1000)),
                      "upper_circuit_limit": round(prev * 1.2, 2), "lower_circuit_limit": round(prev * 0.8, 2),
                      "depth": {"buy": [{"price": round(last - 0.05, 2)}], "sell": [{"price": round(last + 0.05, 2)}]}}
        return out

    def intraday_candles(self, key, minutes=1):
        seen = self._seen(key)
        if minutes == 1:
            return seen
        out = []
        for c in seen:  # shortcut: simple 5-minute buckets from the 1-minute candles; the engine only asks for 1
            if out and int(_minute(c)[3:]) % minutes:
                b = out[-1]
                b.update(high=max(b["high"], c["high"]), low=min(b["low"], c["low"]), close=c["close"],
                         volume=(b.get("volume") or 0) + (c.get("volume") or 0))
            else:
                out.append(dict(c))
        return out

    def historical_candles(self, key, unit, interval, start, end):
        s = self.by_key.get(key) or {}
        return s.get("daily") or [] if unit == "days" else s.get("prev_1m") or []

    def news(self, keys):
        return {}

    def holidays(self):
        return []


class ListTg:
    def __init__(self):
        self.sent, self.n = [], 0

    def send(self, text, buttons=None, reply_to=None, now_ist=None):
        self.n += 1
        self.sent.append(text)
        return self.n

    def edit(self, message_id, text, buttons=None):
        self.sent.append(f"(edit {message_id}) {text}")

    def answer_button(self, callback_id, text=""):
        pass

    def poll(self, offset, wait=25):
        return [], offset


def _council(case, track):
    return {"yes_pct": 60.0, "members": {}, "for": 1, "against": 0, "seconds": 0.0}


def _engine(data, clock, folder):
    store = storage.Local(folder)
    ux, tg = ReplayUx(data, clock), ListTg()
    members = {s: {"industry": v["industry"], "isin": v.get("isin")} for s, v in data["stocks"].items()}
    e = engine.Engine(store=store, data_dir=folder, now=clock, ux=ux, tg=tg, council_fn=_council,
                      charges=charges, sleep=clock.sleep, members=members,
                      filings=lambda symbol: [])
    return e, store, ux, tg


def _plan(data, day):
    """The stand-in AI's orders: the shadow's trades at their entry minute, stop at 1R, target at 2R."""
    out = []
    for t in data["trades"]:
        at = datetime.fromisoformat(f"{day}T{t['entry_time'][11:16]}")
        out.append({"at": at, "symbol": t["symbol"], "side": t["side"], "risk": t["risk_per_share"]})
    return out


def _session(data, day, folder, die_at=None):
    """One replayed day; with die_at, the session stops then (nothing manages its positions afterwards)."""
    d = date.fromisoformat(day)
    clock = Clock(datetime.combine(d, datetime.min.time()).replace(hour=9, minute=14))
    e, store, ux, tg = _engine(data, clock, folder)
    e.start_day()
    store.put(f"claims/{day}-morning", b"")
    e.wait_until(clock().replace(minute=15))
    done = []
    for o in _plan(data, day):
        if die_at and o["at"] >= die_at:
            break
        if o["at"] > clock():
            e.wait_until(o["at"])
        q = ux.quotes([e._key(o["symbol"])]).get(e._key(o["symbol"]))
        if not q:
            continue
        price, sign = q["last_price"], 1 if o["side"] == "BUY" else -1
        tries = []
        for risk in (o["risk"], max(o["risk"], round(price * 0.01, 2))):
            r = e.review_trade(o["symbol"], o["side"], f"{data['variant']} (replay)", price,
                               round(price - sign * risk, 2), round(price + sign * 2 * risk, 2),
                               "the signal", "a replay", 60, "the stop")
            tries.append(r)
            if r.get("allowed") or "cost" not in str(r.get("reason")) or risk == o["risk"] and len(tries) == 2:
                break
        placed = e.place_trade(r["review_id"], "replay") if r.get("allowed") else {"status": "blocked", "reason": r.get("reason")}
        done.append(dict(o, review=r, placed=placed, tries=len(tries), first=tries[0]))
    if die_at:
        if die_at > clock():
            e.wait_until(die_at)
        return e, store, ux, tg, clock, done
    e.wait_until(clock().replace(hour=15, minute=12))
    e.report()
    return e, store, ux, tg, clock, done


def run(day):
    data = json.loads(gzip.decompress(fixture_path(day).read_bytes()))
    checks, lines = {}, []
    with tempfile.TemporaryDirectory() as folder:
        e, store, ux, tg, clock, done = _session(data, day, folder)
        events = journal.read(day, base_dir=folder)
        by = lambda name: [x for x in events if x["event"] == name]  # noqa: E731
        fills, exits = by("fill"), by("exit")
        checks["trades"] = bool(fills) and bool(exits)
        attempts = sum(o["tries"] for o in done)
        checks["proposals"] = len(by("review")) + len([x for x in by("blocked_by_risk_gate") if x.get("at") != "place"]) == attempts > 0
        bad = []
        for x in (x for x in exits if x.get("reason") == "stop"):
            p = next(f for f in fills if f["symbol"] == x["symbol"])
            stop = next(r for r in by("review") if r["review_id"] == p["review_id"])["stop"]
            minute = x["at"][11:16]
            c = next((c for c in ux.by_key[ux.data["stocks"][x["symbol"]]["key"]]["day_1m"] if _minute(c) == minute), None)
            touched = c and (c["low"] <= stop if p["side"] == "BUY" else c["high"] >= stop)
            worse = x["price"] <= stop + 0.05 if p["side"] == "BUY" else x["price"] >= stop - 0.05  # slippage allowed
            if not (touched and worse):
                bad.append(x["symbol"])
        checks["stops"] = not bad
        checks["square_off"] = not e.state["positions"] and all(x["at"][11:16] <= "15:11" for x in exits)
        checks["ledger"] = bool(by("report")) and by("report")[-1]["reconciled"]
        lines += [f"Replay of {day}: " + ("the real AI's" if data["variant"] == "AI" else f"the {data['variant']} shadow's")
                  + f" first {len(done)} trades, through the real engine.",
                  f"{len(by('review'))} reviewed, {len(by('blocked_by_risk_gate'))} blocked by the risk gate, "
                  f"{len(fills)} filled, {len(by('missed'))} missed, {len(exits)} closed "
                  f"(net ₹{sum(x.get('net_rs') or 0 for x in exits):,.2f}); {len(tg.sent)} Telegram messages."]
        lines += [f"  {o['at']:%H:%M} {o['side']} {o['symbol']}: "
                  + (f"its own stop blocked ({o['first'].get('reason')}); with a 1% stop: " if o["tries"] > 1 else "")
                  + (o['placed'].get('status') or '') + (f" ({o['placed'].get('reason')})" if o['placed'].get('reason') else "")
                  for o in done]
        lines += [f"  exit {x['symbol']} {x['at'][11:16]} {x.get('reason')} at ₹{x['price']:,.2f}, net ₹{x.get('net_rs', 0):,.2f}"
                  for x in exits]
        if bad:
            lines.append(f"  stops that did not match the prices: {', '.join(bad)}")
        if not any(x.get("reason") == "stop" for x in exits):
            lines.append("  No stop was touched this day; the stop path is covered by tests/test_engine.py.")
    with tempfile.TemporaryDirectory() as folder:  # the guardian scenario
        die = datetime.fromisoformat(f"{day}T11:00")
        e, store, ux, tg, clock, done = _session(data, day, folder, die_at=die)
        held = sorted(e.state["positions"])
        clock.t = datetime.fromisoformat(f"{day}T15:12")
        out = guardian.run(now=clock(), store=store, data_dir=folder, ux=ux, tg=tg,
                           charges=charges)
        after = storage.get_json(engine.STATE_KEY, store=store)["positions"]
        checks["guardian"] = out.get("closed", []) == held and not after
        lines.append(f"Guardian: the session stopped at 11:00 holding {', '.join(held) or 'nothing'}; at 15:12 the "
                     f"guardian closed {', '.join(out.get('closed', [])) or 'nothing'}.")
    lines.append("Checks: " + ", ".join(f"{k} {'pass' if v else 'FAIL'}" for k, v in checks.items()))
    return checks, "\n".join(lines)


if __name__ == "__main__":
    cmd, day = sys.argv[1], sys.argv[2]
    if cmd == "record":
        import os
        out = record(day, storage.S3(os.environ["UPX_STATE_BUCKET"]))
        print(f"recorded {day}: {out['variant']}, {len(out['trades'])} trades, {len(out['stocks'])} stocks")
    else:
        ok, text = run(day)
        print(text)
        sys.exit(0 if all(ok.values()) else 1)

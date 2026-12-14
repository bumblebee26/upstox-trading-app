"""The live intraday pool's exit rules, one finished 1-minute candle at a time.

They are the shadow exits X3, X4, X5, X7 and X10 (docs/STRATEGIES.md section 1b), written to match shadows/sim.py
candle for candle (tests/test_exits.py checks that). Each week the shadows choose which one each setup uses.
"""
LIVE = ("X3", "X4", "X5", "X7", "X10")
NAMES = {"X3": "trailing stop 1R behind the best price from +1R", "X4": "stop to breakeven at +1R, target 2R",
         "X5": "out after 60 minutes, target 2R", "X7": "out on a 5-minute close back through VWAP",
         "X10": "target 3R"}
DEFAULT = "X4"
MIN_TRADES = 30          # a shadow exit needs this many trades before it can be chosen
TARGET_R = {"X4": 2.0, "X5": 2.0, "X10": 3.0}  # X3 and X7 have no target
TIME_STOP_MIN = 60       # X5
CHOICE_KEY = "shadows/exit_choice.json"


def _minutes(ts):
    return int(ts[11:13]) * 60 + int(ts[14:16])


def bar_end(c):
    """"HH:MM" end of the 5-minute bar if c is its last minute, else None."""
    end = _minutes(c["ts"]) + 1
    return f"{end // 60:02d}:{end % 60:02d}" if (end - 555) % 5 == 0 else None


def new_position_fields(side, entry, stop, rule):
    """The fields a position needs for its exit rule (the engine adds them to the ledger's position)."""
    risk = abs(entry - stop)
    target = entry + TARGET_R[rule] * risk * (1 if side == "BUY" else -1) if rule in TARGET_R else None
    return {"side": side, "entry": entry, "stop": stop, "target": round(target, 2) if target else None,
            "exit_rule": rule, "first_risk": round(risk, 4), "best": entry, "stop_reason": "stop"}


def step(p, c, vwap=None):
    """Apply one finished 1-minute candle. Returns ("exit", reason, price) to close at that price now, or None.
    May move p's stop (trail or breakeven: never wider) or set p["exit_next"] (close at the next minute's open)."""
    long = p["side"] == "BUY"
    if p["exit_rule"] == "X5" and _minutes(c["ts"]) - _minutes(p["opened_at"]) >= TIME_STOP_MIN:
        return "exit", "time", c["open"]
    if (c["low"] <= p["stop"]) if long else (c["high"] >= p["stop"]):
        return "exit", p["stop_reason"], (min(p["stop"], c["open"]) if long else max(p["stop"], c["open"]))
    t = p.get("target")
    if t is not None and ((c["high"] >= t) if long else (c["low"] <= t)):
        return "exit", "target", (max(t, c["open"]) if long else min(t, c["open"]))
    p["best"] = max(p["best"], c["high"]) if long else min(p["best"], c["low"])
    moved, risk = (p["best"] - p["entry"]) if long else (p["entry"] - p["best"]), p["first_risk"]
    if p["exit_rule"] == "X3" and moved >= risk:
        new = round(p["best"] - risk if long else p["best"] + risk, 2)
        if (new > p["stop"]) if long else (new < p["stop"]):
            p["stop"], p["stop_reason"] = new, "trail"
    if p["exit_rule"] == "X4" and moved >= risk and ((p["stop"] < p["entry"]) if long else (p["stop"] > p["entry"])):
        p["stop"], p["stop_reason"] = p["entry"], "breakeven"
    if p["exit_rule"] == "X7" and vwap is not None and bar_end(c) and ((c["close"] < vwap) if long else (c["close"] > vwap)):
        p["exit_next"] = "vwap"
    return None


def choose(days, entries=("E02", "E04", "E05", "E09")):
    """{entry: exit}: for each core entry, the live exit with the best average R across the shadow days given,
    among those with at least MIN_TRADES trades; X4 when none has enough."""
    out = {}
    for e in entries:
        stats = {}
        for x in LIVE:
            rs = [t["r"] for d in days for t in ((d.get("variants") or {}).get(f"{e}-{x}") or {}).get("trades", [])]
            if len(rs) >= MIN_TRADES:
                stats[x] = sum(rs) / len(rs)
        out[e] = max(stats, key=stats.get) if stats else DEFAULT
    return out

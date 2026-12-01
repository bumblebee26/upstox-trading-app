"""After a rehearsal session or pool run: one Telegram line with what would have happened (nothing real placed).

Usage: python scripts/rehearsal_report.py morning|afternoon|swing|long_term   (only with UPX_REHEARSAL set)
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import storage  # noqa: E402
from trader import messages, telegram  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
POOLS = ("swing", "long_term")


def _n(k, one, many):
    return f"{k} {one if k == 1 else many}"


def summary(phase, events, captured):
    count = lambda e: sum(1 for x in events if x.get("event") == e)  # noqa: E731
    fills = count("fill")
    if phase in POOLS:
        plan = [f'{"buy" if side == "buys" else "sell"} {", ".join(b["symbol"] for b in (x.get("final") or {}).get(side) or [])}'
                for x in events if x.get("event") == "decision" for side in ("buys", "sells")
                if (x.get("final") or {}).get(side)]
        return (f"{phase} pool, nothing real placed: {'plan ' + ', '.join(plan) if plan else 'no buys or sells'}; "
                f"{_n(fills, 'would-be trade', 'would-be trades')}; {captured} Telegram messages kept in the log.")
    exits = [x for x in events if x.get("event") == "exit"]
    parts = [_n(count("review"), "proposal", "proposals"), _n(fills, "would-be trade", "would-be trades"),
             f"{len(exits)} closed" + (f" ({messages.inr(sum(x.get('net_rs') or 0 for x in exits), sign=True)})" if exits else "")]
    for e, label in (("skipped", "skipped"), ("not_approved", "not approved"), ("pass", "passed"),
                     ("blocked_by_risk_gate", "blocked by the risk gate")):
        if count(e):
            parts.append(f"{count(e)} {label}")
    return f"{phase} session, nothing real placed: {', '.join(parts)}; {captured} Telegram messages kept in the log."


def _events(store, day, phase):
    name = f"journal/{day}-{phase}.jsonl" if phase in POOLS else f"journal/{day}.jsonl"
    latest = {}
    for line in (store.get(name) or b"").decode("utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        latest.pop(e.get("event_id"), None)
        latest[e.get("event_id")] = e
    return list(latest.values())


if __name__ == "__main__":
    if not storage.rehearsal():
        sys.exit("only for rehearsals (UPX_REHEARSAL)")
    phase, day = sys.argv[1], datetime.now(IST).date().isoformat()
    store = storage.backend()
    events = _events(store, day, phase)
    if phase in ("morning", "afternoon"):  # the day's file holds both phases; keep this phase's half
        events = [e for e in events if (str(e.get("written_at") or "")[11:16] < "12:25") == (phase == "morning")]
    telegram.notify(summary(phase, events, len(store.list(f"telegram-log/{day}/"))))

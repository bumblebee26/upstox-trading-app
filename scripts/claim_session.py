"""Claim today's session phase once, so the manual start, the kicker and the cron backup can't run it twice.

Usage: python scripts/claim_session.py PHASE [--window HH:MM-HH:MM]
Exit code 0: run it. 3 (SKIP): not running (outside the window, or already ran today); the workflow marks this as
skipped, not failed. Any other non-zero code is a real error.
PHASE: morning|afternoon|swing|long_term|shadows|nse|brief
--window: only for starts by GitHub's backup cron, which can run hours late (10 h on 30 Nov). Outside the
India-time window the run does nothing and claims nothing, so a late backup never sends a stale brief or
runs after midnight as the next day (which would block that day's real run).
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import storage  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
SKIP = 3
PHASES = ("morning", "afternoon", "swing", "long_term", "shadows", "nse", "brief")


def outside(window, now):
    """True if now (India time) is outside "HH:MM-HH:MM"; no window means always inside."""
    if not window:
        return False
    start, end = (datetime.strptime(t, "%H:%M").time() for t in window.split("-"))
    return not start <= now.time().replace(second=0, microsecond=0) <= end


if __name__ == "__main__":
    args = sys.argv[1:]
    phase = args[0] if args else ""
    if phase not in PHASES:
        sys.exit(f"phase must be one of {', '.join(PHASES)}")
    window = args[args.index("--window") + 1] if "--window" in args else None
    now = datetime.now(IST)
    if outside(window, now):
        print(f"{phase}: backup start at {now:%H:%M} is outside {window} IST; not running")
        sys.exit(SKIP)
    day = now.date().isoformat()
    if storage.backend().claim(f"claims/{day}-{phase}"):
        print(f"claimed {day} {phase}")
    else:
        print(f"{day} {phase} already ran today; not starting again")
        sys.exit(SKIP)

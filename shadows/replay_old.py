"""One-off (owner, 28 Dec): replay the signals vetoed or skipped on 14-24 Dec the way they are replayed since 28 Dec (the
real stop, after charges), so the Scorecard's matrix starts on 14 Dec. Each old result is replaced (same event_id);
nothing else in the journal changes. Remove this file, its test and replay-vetoes.yml once the numbers are checked.

  python -m shadows.replay_old
"""
import tempfile
from datetime import date

from core import journal, storage, upstox
from lakehouse import sync
from shadows import run as shadow_run

DAYS = [date(2026, 12, d) for d in (14, 15, 16, 17, 18, 21, 22, 23, 24)]


def run(days, store, ux=upstox, upload=sync.upload):
    failed = []
    for d in days:
        day, base = d.isoformat(), tempfile.mkdtemp()
        journal.restore(day, base_dir=base, mirror=store)
        events = journal.read(day, base_dir=base)
        filled = {e.get("review_id") for e in events if e["event"] == "fill"}
        keys = {e["key"] for e in events if e["event"] == "review" and e["review_id"] not in filled}
        candles = {}
        for key in sorted(keys):
            candles[key] = ux.historical_candles(key, "minutes", 1, d, d)
        missing = [k for k, c in candles.items() if not c]
        if missing:  # a half-replayed day would mix the two ways of judging
            failed.append(day)
            print(f"{day}: left as it was, no prices for {', '.join(missing)}")
            continue
        out = shadow_run.skipped_outcomes(events, candles)
        for o in out:
            journal.append(day, "skip_outcome", base_dir=base, event_id=f"{o['review_id']}-outcome", **o)
        body = (journal._path(day, base)).read_bytes()
        store.put(f"journal/{day}.jsonl", body)  # once a day of signals, not once a signal
        upload(f"{sync.VOLUME}/journal/{day}.jsonl", body)  # the evening sync only looks 3 days back
        vetoed = [o["r"] for o in out if o["vetoed"]]
        print(f"{day}: {len(out)} replayed, {len(vetoed)} vetoes, average {sum(vetoed) / max(1, len(vetoed)):+.2f}R, "
              f"lowest {min(vetoed, default=0):+.2f}R, highest {max(vetoed, default=0):+.2f}R")
    if failed:
        raise SystemExit(f"not replayed: {', '.join(failed)}")


if __name__ == "__main__":
    run(DAYS, storage.backend())

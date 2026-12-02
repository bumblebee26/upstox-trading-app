"""Save a trading session's step-by-step record (every tool call and the AI's reasoning) to the bucket, and print
the AI's final summary into the Actions log. The record is not kept as a GitHub artifact because the repo is public.

Usage: python scripts/save_transcript.py <record.jsonl> <phase>
       python scripts/save_transcript.py --reason <record.jsonl>    why the session stopped, for the alert
       python scripts/save_transcript.py --reason-log <log>         the same from a job's error log (pools)
"""
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import storage  # noqa: E402


def save(path, phase, day, store=None):
    """Upload the record to transcripts/<day>-<phase>.jsonl and return the summary, tool counts and minutes."""
    path = Path(path)
    if not path.exists():
        return {"summary": f"no session record at {path}", "tools": {}, "minutes": None}
    body = path.read_bytes()
    (store or storage.backend()).put(f"transcripts/{day.isoformat()}-{phase}.jsonl", body)
    return parse(body)


def parse(body):
    """The record's final summary, tool-call counts and minutes."""
    tools, summary, minutes = Counter(), "", None
    for line in body.decode("utf-8", "replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue  # a stray non-JSON line must not lose the rest of the record
        if row.get("type") == "assistant":
            for part in (row.get("message") or {}).get("content") or []:
                if part.get("type") == "tool_use":
                    tools[part["name"].removeprefix("mcp__trader__")] += 1
        elif row.get("type") == "result":
            summary = row.get("result") or ""
            minutes = round((row.get("duration_ms") or 0) / 60000, 1)
    return {"summary": summary, "tools": dict(tools), "minutes": minutes}


IST = timezone(timedelta(hours=5, minutes=30))


def reason(summary):
    """One short line on why the session stopped, from its final message."""
    first = (summary or "").strip().splitlines()[0][:150] if (summary or "").strip() else ""
    m = re.search(r"hit your .*?limit.*?resets (\d{1,2})(?::(\d{2}))?\s*(am|pm)\s*\(UTC\)", first, re.I)
    if m:
        hour = int(m[1]) % 12 + (12 if m[3].lower() == "pm" else 0)
        at = datetime(2000, 1, 1, hour, int(m[2] or 0), tzinfo=timezone.utc).astimezone(IST)
        return f"Claude usage limit reached (resets {at:%H:%M} IST)"
    if re.search(r"invalid api key|/login|oauth|authenticat|unauthori", first, re.I):
        return "Claude login failed (the token is wrong or expired)"
    return first or "no reason in the session record"


def reason_from_log(text):
    """The reason from an error log: the line saying Claude stopped, else the last line."""
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    hit = next((x.split("Claude stopped:", 1)[1].strip() for x in reversed(lines) if "Claude stopped:" in x), None)
    return reason(hit if hit is not None else (lines[-1] if lines else ""))


if __name__ == "__main__":
    if sys.argv[1] == "--reason-log":
        log = Path(sys.argv[2])
        print(reason_from_log(log.read_text("utf-8", "replace") if log.exists() else ""))
        sys.exit(0)
    if sys.argv[1] == "--reason":
        record = Path(sys.argv[2])
        print(reason(parse(record.read_bytes())["summary"] if record.exists() else "no session record"))
        sys.exit(0)
    day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    out = save(sys.argv[1], sys.argv[2], day)
    print(out["summary"])
    print(f"\ntool calls: {out['tools']}  ·  minutes: {out['minutes']}")

"""Once a day, warn on Telegram from 7 days before a token expires (28 Dec: the GitHub one expired and no job started).

Runs in the 08:50 lakehouse job, which can already read every token. A token itself is never printed or saved. Not here
because they have no expiry date: the Telegram bot's token, the AWS key and the US prices key.
Usage: python -m scripts.check_tokens
"""
import base64
import hashlib
import json
import os
import urllib.request
from datetime import date, datetime, timedelta, timezone

from core import ssm, storage, upstox
from lambdas import kicker
from trader import telegram

WARN_DAYS = 7
IST = timezone(timedelta(hours=5, minutes=30))
GITHUB_HEADER = "github-authentication-token-expiration"
SEEN_KEY = "tokens/claude.json"
CLAUDE_SINCE = date(2026, 11, 26)  # the platform's first secrets were added this day


def github():
    """GitHub puts the expiry date in every reply to a token that has one."""
    req = urllib.request.Request(f"https://api.github.com/repos/{kicker.REPO}/actions/workflows?per_page=1",
                                 headers={"Authorization": f"Bearer {ssm.get(kicker.TOKEN_PARAM)}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        text = resp.headers.get(GITHUB_HEADER)
    return date.fromisoformat(text[:10]) if text else None


def upstox_token():
    """The Upstox token carries its own expiry date."""
    body = ssm.get(upstox.TOKEN_PARAM).split(".")[1]
    exp = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))).get("exp")
    return datetime.fromtimestamp(exp, IST).date() if exp else None


def databricks():
    """The date the owner saves beside the token: the token itself may not list tokens, and shouldn't (28 Dec)."""
    saved = os.environ.get("DATABRICKS_TOKEN_EXPIRES", "").strip()
    if saved.lower() == "never":
        return None
    try:
        return date.fromisoformat(saved[:10])
    except ValueError:
        raise ValueError("add the variable DATABRICKS_TOKEN_EXPIRES, like 2027-02-24 or never, in the GitHub "
                         "environment trading") from None


def claude(today, store):
    """shortcut: Claude's token lasts a year but nothing says when it was made, so the year counts from the day this
    job first saw it (a fingerprint is kept, not the token); read the real date if Claude Code ever shows it."""
    mark = hashlib.scrypt(os.environ["CLAUDE_CODE_OAUTH_TOKEN"].encode(), salt=b"upx", n=2**14, r=8, p=1).hex()[:16]
    seen = storage.get_json(SEEN_KEY, store=store)
    if not seen or seen["mark"] != mark:
        seen = {"mark": mark, "since": (today if seen else CLAUDE_SINCE).isoformat()}
        storage.put_json(SEEN_KEY, seen, store=store)
    return date.fromisoformat(seen["since"]) + timedelta(days=365)


def run(today, checks, store, send):
    """checks: [(name, how to renew, function returning its expiry date or None)]."""
    if not store.claim(f"claims/{today}-tokens"):
        return
    lines = []
    for name, renew, expiry in checks:
        try:
            expires = expiry()
        except Exception as err:  # noqa: BLE001 - one failed check must not hide the others
            lines.append(f"{name}: could not check when it expires ({str(err)[:160]}).")
            continue
        print(f"{name}: {expires or 'no expiry date'}")
        left = (expires - today).days if expires else None
        if left is not None and left <= WARN_DAYS:
            when = "today" if left == 0 else "already past" if left < 0 else f"{left} day{'s' * (left != 1)} left"
            lines.append(f"{name} expires on {expires.day} {expires:%b} ({when}). {renew}")
    if lines:
        send("🔑 Tokens\n" + "\n".join(lines))


if __name__ == "__main__":
    day, state = datetime.now(IST).date(), storage.backend()
    run(day, [
        ("The GitHub token that starts every job", "Regenerate it on GitHub, then save it in AWS Parameter Store as "
         "/upx/github-dispatch-token.", github),
        ("The Upstox token", "Make a new Analytics token at Upstox, then save it in AWS Parameter Store as "
         "/upx/upstox-analytics-token.", upstox_token),
        ("The Databricks token", "Make a new one in Databricks, save it as DATABRICKS_TOKEN in the GitHub environments "
         "trading and infra, and put its date in the variable DATABRICKS_TOKEN_EXPIRES (trading).", databricks),
        ("The Claude token", "Run claude setup-token, then save it as CLAUDE_CODE_OAUTH_TOKEN in the GitHub environment "
         "trading.", lambda: claude(day, state)),
    ], state, telegram.notify)

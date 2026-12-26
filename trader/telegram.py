"""Telegram Bot API (standard library). Only the owner's chat is obeyed; every sent message is also saved
to the state bucket under feed/<day>/ for the app's Feed tab.

Until switch-over this is the second bot (/upx/telegram-bot-token-v2); UPX_TELEGRAM_TOKEN_PARAM changes it.
In a rehearsal (UPX_REHEARSAL) nothing is sent: each message is kept under telegram-log/<day>/ in the
rehearsal store, no updates come in (auto mode places the would-be trades), and only notify() reaches the
owner, marked "Rehearsal:".
"""
import itertools
import json
import logging
import re
import os
import time
from datetime import datetime, timedelta, timezone

from core import http, ssm, storage

IST = timezone(timedelta(hours=5, minutes=30))
log = logging.getLogger("upx")
TOKEN_PARAM = os.environ.get("UPX_TELEGRAM_TOKEN_PARAM", "/upx/telegram-bot-token-v2")
CHAT_PARAM = "/upx/telegram-chat-id"


# The bot's command menu (Telegram shows it on "/"), in the order shown. trader/engine.py answers each one.
COMMANDS = [
    ("ledger", "Intraday pool: balance, today's P&L and trades, open positions"),
    ("exit", "Close an intraday position now, e.g. /exit TCS"),
    ("pause", "No new intraday entries until /resume; open positions are still managed"),
    ("stop", "Kill switch: no new intraday entries until /resume"),
    ("resume", "Allow new intraday entries again"),
    ("auto", "/auto on: the AI places trades itself; /auto off: each trade waits for your YES"),
    ("lessons", "The lessons the trader learnt from its last trades (every 2 weeks)"),
    ("drop", "Remove a lesson: tap the link beside it"),
    ("help", "All commands"),
]


def help_text():
    return "\n".join(f"/{name} – {what}" for name, what in COMMANDS)


def set_commands():
    _api("setMyCommands", commands=[{"command": c, "description": d} for c, d in COMMANDS])


def _chat_id():
    return ssm.get(CHAT_PARAM)


def _api(method, **params):
    token = ssm.get(TOKEN_PARAM)
    body = http.request("POST", f"https://api.telegram.org/bot{token}/{method}",
                        headers={"Content-Type": "application/json"}, data=json.dumps(params).encode(),
                        timeout=40, log_url=f"telegram {method}")  # never log the token
    reply = json.loads(body)
    if not reply.get("ok"):
        raise RuntimeError(f"telegram {method}: {reply.get('description')}")
    return reply["result"]


def _markup(buttons):
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]}


_ids = itertools.count(1)


def _capture(kind, **fields):
    """A rehearsal's message, kept in the log instead of sent; returns a stand-in message id."""
    mid = next(_ids)
    now = datetime.now(IST)
    storage.put_json(f"telegram-log/{now:%Y-%m-%d}/{now:%H%M%S}-{mid:04d}.json",
                     {"kind": kind, "ts": now.isoformat(timespec="seconds"), "id": mid, **fields})
    return mid


def notify(text):
    """A message that always reaches the owner (rehearsal summaries and failures), marked in a rehearsal."""
    return _send(("Rehearsal: " if storage.rehearsal() else "") + text)


def send(text, buttons=None, reply_to=None, now_ist=None):
    if storage.rehearsal():
        return _capture("send", text=text, buttons=buttons, reply_to=reply_to)
    return _send(text, buttons, reply_to, now_ist)


_LINK = re.compile(r"Upstox ↗ (https://\S+)")


def _short_links(text):
    """'Upstox ↗ <address>' shows as 'Upstox ↗' with the address behind it (a text link), so messages stay short;
    the feed copy keeps the address for the app. Returns (text, entities); offsets count UTF-16 units."""
    shown, entities, at = "", [], 0
    for m in _LINK.finditer(text):
        shown += text[at:m.start()]
        offset = len(shown.encode("utf-16-le")) // 2
        shown += "Upstox ↗"
        entities.append({"type": "text_link", "offset": offset, "length": len("Upstox ↗".encode("utf-16-le")) // 2,
                         "url": m[1]})
        at = m.end()
    return shown + text[at:], entities


def _text_params(text):
    shown, entities = _short_links(text[:4000])
    return {"text": shown, **({"entities": entities} if entities else {})}


def _send(text, buttons=None, reply_to=None, now_ist=None):
    params = {"chat_id": _chat_id(), **_text_params(text), "disable_web_page_preview": True}
    if buttons:
        params["reply_markup"] = _markup(buttons)
    if reply_to:
        params["reply_parameters"] = {"message_id": reply_to}
    mid = _api("sendMessage", **params)["message_id"]
    now = now_ist or datetime.now(IST).isoformat(timespec="seconds")
    storage.put_json(f"feed/{now[:10]}/{now[11:19].replace(':', '')}-{mid}.json",
                     {"ts": now, "id": mid, "text": text, "reply_to": reply_to})
    return mid


def edit(message_id, text, buttons=None):
    if storage.rehearsal():
        _capture("edit", message_id=message_id, text=text)
        return
    params = {"chat_id": _chat_id(), "message_id": message_id, **_text_params(text)}
    if buttons is not None:
        params["reply_markup"] = _markup(buttons)
    _api("editMessageText", **params)


def set_buttons(message_id, buttons):
    """Replace a sent message's buttons (a rating marks the chosen 👍 or 👎)."""
    if storage.rehearsal():
        return
    _api("editMessageReplyMarkup", chat_id=_chat_id(), message_id=message_id, reply_markup=_markup(buttons))


def answer_button(callback_id, text=""):
    if storage.rehearsal():
        return
    try:
        _api("answerCallbackQuery", callback_query_id=callback_id, text=text)
    except RuntimeError as err:  # a tap answered after Telegram's time limit: the action itself still goes ahead
        if "query is too old" not in str(err) and "query ID is invalid" not in str(err):
            raise
        log.info("tap answered too late for its popup: %s", callback_id)


def poll(offset, wait=25):
    """New updates from the owner's chat only: commands, button taps, reactions. Returns (updates, next offset)."""
    if storage.rehearsal():
        time.sleep(wait)  # nothing comes in; keep the session's pace
        return [], offset
    raw = _api("getUpdates", offset=offset, timeout=wait,
               allowed_updates=["message", "callback_query", "message_reaction"])
    owner = str(_chat_id())
    out = []
    for u in raw:
        offset = max(offset, u["update_id"] + 1)
        if "message" in u and str(u["message"]["chat"]["id"]) == owner and u["message"].get("text"):
            out.append({"kind": "command", "text": u["message"]["text"].strip()})
        elif "callback_query" in u and str(u["callback_query"]["message"]["chat"]["id"]) == owner:
            msg = u["callback_query"]["message"]
            out.append({"kind": "button", "id": u["callback_query"]["id"], "data": u["callback_query"]["data"],
                        "message_id": msg.get("message_id"), "sent": msg.get("date"),
                        "buttons": [[(b["text"], b.get("callback_data")) for b in row]
                                    for row in (msg.get("reply_markup") or {}).get("inline_keyboard", [])]})
        elif "message_reaction" in u and str(u["message_reaction"]["chat"]["id"]) == owner:
            emoji = [r.get("emoji") for r in u["message_reaction"].get("new_reaction", []) if r.get("type") == "emoji"]
            out.append({"kind": "reaction", "message_id": u["message_reaction"]["message_id"],
                        "emoji": emoji[0] if emoji else None})
    return out, offset

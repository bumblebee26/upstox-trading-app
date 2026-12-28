# Telegram bot: commands and messages

*What you can send the bot, what it answers, and what it sends on its own. Paper trading with dummy money only:
nothing here places a real order. As of 4 Dec 2026.*

The bot answers only the owner's chat (`/upx/telegram-chat-id`); a message from anyone else is ignored. The menu
below shows when you type "/" in the chat. It is set from `trader/telegram.py` (`COMMANDS`) each time the responder
Lambda starts, so a deploy refreshes it within a minute.

## 1. Commands

Every command acts on the **intraday pool** only. The swing and long-term pools run once a day at 20:45 (long-term
also Sat 10:15) and have no commands; their messages carry 👍/👎 buttons for rating.

| Command | What it does |
|---|---|
| `/ledger` | Intraday balance, today's P&L after charges, today's trades, and each open position with its stop |
| `/exit SYMBOL` | Closes that intraday position now, at the next price, e.g. `/exit TCS` |
| `/pause` | No new intraday entries until `/resume`. Open positions are still managed (stops, trailing, 15:15 square-off) |
| `/stop` | The kill switch: no new intraday entries until `/resume`. Today it acts the same as `/pause` |
| `/resume` | New intraday entries allowed again. Also resets the drawdown brake's peak to today's balance |
| `/auto on` | The AI places each trade itself once the risk gate allows it (the default) |
| `/auto off` | Each trade the risk gate allows waits up to 3 minutes for your ✅ YES; no answer means no trade |
| `/lessons` | The lessons in force for each pool (learnt every two weeks from its own trades), with their evidence |
| `/drop_I2` | The link beside each lesson: a tap removes it at once. Typing `/drop I2` works too (a small L counts as a capital I); `/drop` alone lists the lessons |
| `/help` | The list above. `/start` and any unknown command give the same list |

`/balance` and `/status` are other names for `/ledger`. `/pause` and `/stop` stay on across days until `/resume`.

The commands never loosen a limit: the risk gate in `trader/risk.py` checks every trade whatever you send, and a
stop is never widened.

## 2. Buttons and reactions

| Where | Button | What it does |
|---|---|---|
| A trade waiting for you (auto off) | ✅ YES / ❌ NO | Places the trade, or drops it |
| A placed intraday trade | EXIT | Closes it now, like `/exit` |
| A placed intraday trade | ℹ️ Full reasons | The signal and the watchlist reason, and the exit rule code runs (before 13 Dec it found nothing once the trade was placed) |
| A trade, or a swing or long-term decision | 👍 / 👎 | Rates the decision; the ratings feed "Your calls" in the app. A tap pops "👍 saved" and marks the button with ✅ (from 14 Dec); tap the other one to change it. During market hours the session answers within about 25 seconds; otherwise the responder within a minute, which is too late for Telegram's popup, so outside the session the ✅ alone confirms the vote (fixed 18 Dec: the late popup's error used to stop the vote before the ✅) |

Every trade message (entry and close) and each swing or long-term report ends with "Upstox ↗", a short link to the stock's Upstox page (one per stock ordered; from 18 Dec). It is sent as plain text with the address behind the words (a Telegram text link), and the app's feed copy keeps the address, so it opens from Telegram and from TFeed.

A 👍 or 👎 *reaction* on a trade message counts the same as the button. Voting is open for 24 hours after the trade's message (from 16 Dec; `trader/engine.py` `VOTE_HOURS`): after that the button answers "Voting closed" and nothing is saved, and a reaction is ignored. Before 16 Dec a button counted at any time and a reaction only until the next morning's session.

A signal's trade message (from 14 Dec) shows the target its exit rule sets from the actual fill (or "🎯 none" for a
trailing or VWAP exit), the risk from the fill, and an "Exit:" line naming the rule.

## 3. Who answers, and when

| When | Who answers | Delay |
|---|---|---|
| A trading session is running (about 08:58–15:30 on market days) | The session itself (`trader/engine.py`) | Within a minute (checked while it waits for each 5-minute candle) |
| Any other time, including nights and weekends | The responder Lambda, `upx-responder`, every minute | Up to a minute |
| 08:50–09:10 and 12:20–12:45 on weekdays | Nobody, while the sessions start and hand over; your message waits | Answered after the window |

Both read and write the same saved state, so a `/pause` sent at night holds for the next morning's session.

## 4. What the bot sends on its own

| Time (IST) | Message |
|---|---|
| 08:40 market days | Morning brief: overnight markets, results, filings, deals, stocks to watch, a one-line read |
| First session start | ☀️ The day's opening line (once a day; the afternoon session doesn't repeat it): intraday balance and the day's risk; 🏖 on a holiday |
| During the session | Each trade (with its buttons), stop moves 🛑, exits with net P&L after charges |
| Session end | 📒 Day report: trades, wins, P&L after charges, and whether the ledger and journal agree |
| 20:45 | Swing and long-term decisions, with 👍/👎 |
| 08:50, Monday to Saturday | 🔑 a token that expires within 7 days and how to renew it; nothing on other days |
| Any time something fails | ⚠️ alerts: no session by 09:10, a silent session (the guardian), a session that stopped and why, the kicker unable to start a job (not sent when GitHub answers with an error but the run started anyway) |

## 5. Rehearsals

With `UPX_REHEARSAL` set on a workflow, its messages are kept in `rehearsal/telegram-log/` in the state bucket
instead of sent; only the failure alerts and the one-line rehearsal summary reach the chat, marked "Rehearsal:".
Live paper trading (from Mon 7 Dec) sends everything.

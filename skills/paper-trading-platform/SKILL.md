---
name: paper-trading-platform
description: Build, extend or run an AI paper-trading platform for stocks (dummy money), end to end - an AI trader inside risk limits held in code, realistic fills and costs, rule-based shadow strategies, backtests, a Telegram bot, a phone app and scheduled cloud jobs on free plans. Use whenever someone wants to build a paper trader, trading bot, AI trading agent or strategy tester, add a risk gate, shadow strategies or a backtest to one, or work out why one gives results too good to be true, even if they never say "paper trading". Worked example is NSE (India) on the Upstox API.
license: Apache-2.0
---

# Paper-trading platform

How to build and run a platform that answers one question: **does any way of trading these stocks make money after
all costs?** The worked example is a running system for Indian stocks (NSE), and its code is public:
[upstox-trading-app](https://github.com/bumblebee26/upstox-trading-app). Read that code for the detail; this skill
gives the design, the order to build in and the mistakes already paid for.

## Say this to the user first

- It is paper trading: dummy money, never investment advice.
- The worked example has **not** found a rule that passes its own bar for real money. In its 2022-26 backtest, 0 of 82
  rules had an edge in both test periods. Expect "no" as the likely answer; a platform that can say "no" is working.
- Paper results flatter. Real orders also face queues, partial fills and outages that this design doesn't model.

## Rules that don't bend

Each one exists because an AI, a bug or a tired person will otherwise break it.

1. **No route to real money.** Use a read-only market-data token. No order-placing token, no broker or bank link. If
   the user asks to connect real orders, explain that this design isn't built or tested for it, and point to the bar
   in [testing](references/testing.md).
2. **The AI decides; code guards the money.** Size, limits, costs, fills and stops are code. A prompt explains the
   limits but never enforces them.
3. **A stop may tighten, never widen.** A refusal by the risk gate is final; the AI may not retry with another stop
   to get past it.
4. **Every result is after costs:** charges, half the bid/ask spread and slippage.
5. **Limits change only at a planned review**, not after a bad day, and each change is written in a decision register.
6. **Tests stay apart from trades.** A shadow strategy never touches a real pool, and the AI never sees backtest
   results or price forecasts.
7. **Secrets are typed in by the user** in the cloud console or repo settings: never in chat, code or a commit.

## Build order

Build one step at a time and check it before the next. Agree the plan with the user before writing code.

| Step | Build | Done when |
|---|---|---|
| 1 | Goal, pools (capital, holding time), the bar for real money, the decision register | Written down before any result exists |
| 2 | Storage, market-data client with one rate limiter, holiday calendar, cost formula | Costs match the broker's own charges for a few sample orders |
| 3 | Risk gate and ledger | Tests cover every refusal, the size, and the stop that can't widen |
| 4 | Fills, exits and the journal | A recorded day replays offline to the same trades |
| 5 | AI session with a small set of tools | A rehearsal day runs with every write kept apart from live |
| 6 | Shadow strategies using **the same code** as live signals, fills and costs | A shadow and the live pool agree on a shared trade |
| 7 | Schedules, alerts and a safety net for a dead session | Killing a session mid-day still closes its positions |
| 8 | Reports: messages, app, analytics tables | Totals match the ledger, all counted from one start date |
| 9 | Backtest, reviews, lessons | The backtest reproduces the shadows on days both cover |

If the user only wants part of this (a risk gate, a backtest), do that part and check it against the same rules. For a
first version, steps 1 to 4 plus one shadow on a laptop are enough; the cloud can wait.

## Which guide to open

| The task | Open |
|---|---|
| Choose services, lay out the code, set up accounts and secrets | [references/architecture.md](references/architecture.md) |
| Risk limits, sizing, stops, fills, exits, what the AI may do | [references/trading.md](references/trading.md) |
| Shadows, backtests, comparing strategies, "is this good enough?" | [references/testing.md](references/testing.md) |
| Schedules, alerts, reviews, lessons, cloud cost | [references/operations.md](references/operations.md) |
| A result looks odd or too good, or before any review | [references/mistakes.md](references/mistakes.md) |

## Adapting it

- **Another market or broker:** replace the data client, cost formula, holiday calendar, trading hours, forced-close
  time and short-selling rules. Look these up on the exchange's and broker's own pages; they change, and the numbers in
  this skill are for NSE in December 2026.
- **Another capital size:** recompute the cost floor. Fixed charges per order hurt small pools most.
- **No AI trader:** keep everything and let a rule strategy take the signals. That is also the baseline any AI has to beat.

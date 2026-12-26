# Plan and status

*Where the platform stands, what comes next, and the limits it works within. Replaces the rebuild plan (approved
26 Nov 2026), now that the rebuild is built. As of 25 Dec 2026, after review 2. Dummy money only.*

## 1. Where things stand

The rebuild is done: one repository on Upstox replaces `paper-trader` and `stocks_lakehouse`, which were wound down
on 1 Dec and are archived (their docs: `SHUTDOWN.md` in each). Nothing here uses their resources.

| Part | State |
|---|---|
| Intraday AI trader | Live on paper from Mon 7 Dec; the current rules (list, signals, take or veto) from Mon 14 Dec |
| Swing and long-term pools | Live on paper from Mon 7 Dec; fresh ledgers from Mon 14 Dec |
| Risk gate, fills, costs | Next-bar fills with spread and slippage; Upstox's own charges; stops moved out to the cost floor (14 Dec) |
| Shadows (82 intraday, 31 swing, 13 long-term) | Every weekday at 16:10 on paper; the core setups use the live cost floor from 28 Dec |
| Minute history | 495 stocks and 21 indices, Jan 2022 – Nov 2026; the backfill is run by hand before a backtest |
| Backtest | 3 Dec: no intraday rule holds up. 25 Dec, on the live stop floor: **0 of 82 rules hold up, and none passes the bar on any of 8 day types** |
| Lakehouse, dashboard, phone app, stories, guardian | Running |
| Lessons | The first run on Sat 26 Dec failed (fixed the same day); started by hand after the fix, then every 14 days |
| Real money | **Off.** The bar (`docs/GOAL.md`) is unchanged and not met |

**Real intraday trades, 14–24 Dec:** 59 trades, +₹955 after charges, 39% winners. Charges took ₹1,194 of the ₹2,150
made before them. That is too few trades to tell skill from luck.

## 2. What comes next

| When | Step | Who |
|---|---|---|
| Sat 26 Dec, 10:15 | First long-term decision with the 200-day trend check and no event-only buys | automatic |
| Sat 26 or Sun 27 Dec | First two-weekly lessons, started by hand after the fix; then Sat 9 Jan, 11:30 | Claude, then automatic |
| Mon 28 Dec | First session where the AI sees results due today and big deals; first shadow day on the live cost floor (from 16:10: mornings-only O4 shadows, day types, taken trades replayed like vetoed ones) | automatic |
| Early Jan, if a backtest is wanted | Run the backfill by hand (Actions › Backfill) to add December, then the backtest; its paper check gets its first shared days | owner |
| From 12 Jan | Results season: check that "results due today" shows in the brief and that the AI uses it | Claude |
| January review (date to be set) | **Does the AI add value?** The trades it took against the signals it vetoed from 28 Dec, both on the live stop floor and after charges; signals the risk gate blocked are kept apart. Taken trades are replayed the same way as the vetoed ones, so both sides are measured alike. About a month (100 or more taken trades) can show only a gap of roughly 0.2R or more. It replaces the plan to switch strategies by day type: the replay of 25 Dec found none that passes the bar | owner |
| Monthly | Review: clean-up list, docs, Field Guide, code limits | owner |

## 3. Backlog (not started)

- Swing and long-term backtests on the daily history.
- Shadows still missing data: S25 (futures open interest), L11–L14 (10 years of statements), A03 (AI exits
  matched to rule trades), S19 and S23 (chart patterns).
- The gold and silver Close to home chart on IBJA's own daily rates (skipped 3 Dec).
- Clean-up list for January: `Engine.screen` (unused).

## 4. Limits we work within

- **Upstox** (per API, per user): 50 a second, 500 a minute, 2,000 per 30 minutes. One limiter in
  `core/upstox.py` paces every caller, backs off on a 429 and counts calls per API per day. Planned use stays under
  10% in market hours; backfills and fundamentals run outside them.
- **AWS free plan:** only S3, Lambda, EventBridge Scheduler, SSM, IAM and CloudWatch Logs. The owner checks the
  plan's end date and credits in Billing. A $5 monthly budget (`upx-monthly`) emails at $1 and $5.
- **Databricks Free Edition:** one pipeline at a time and a daily compute quota; the dashboard queries only when
  opened.
- **GitHub:** public repo (free minutes, rulesets); scheduled workflows can run hours late, so time-critical runs
  start from the AWS kicker.
- **Claude:** the owner's subscription and its 5-hour limit, shared by the trader, the pools and the stories; heavy
  Claude work stays out of 09:00–15:30.

## 5. How work is done

Each change: a short plan, the owner says "go", tests first for new logic, a pull request with light and dark
screenshots for screen changes, the owner says "merge", then approves the Terraform apply. Code limits change only
at reviews. See `CLAUDE.md`.

## 6. How the rebuild went (for the record)

| Date | Milestone |
|---|---|
| 26 Nov | Rebuild plan approved: one repo, Upstox as the data source, fresh ledgers |
| 27 Nov | First live day showed problems; trading turned off until go-live; history copied once from the old lakehouse |
| 1 Dec | Old platform wound down; rehearsals (Plan B) agreed; replay of a recorded day in CI |
| 2 Dec | Dashboard, backfill, next-bar fills, cost gate in the shadows, failure reasons in alerts, rehearsal ledgers |
| 3 Dec | Brief and fill fixes, app refresh and flags, stories, cost formula matched to Upstox, backfill done, first backtest |
| 4 Dec | Field Guide and this doc set; stories reach the app; go-live pull request and the bot's command menu |

After go-live: 7 Dec live paper trading · 12–14 Dec review 1, the current intraday rules and fresh ledgers ·
24–25 Dec review 2 (`docs/DECISIONS.md`).

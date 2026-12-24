# Plan and status

*Where the platform stands, what comes next, and the limits it works within. Replaces the rebuild plan (approved
26 Nov 2026), now that the rebuild is built. As of 4 Dec 2026. Dummy money only.*

## 1. Where things stand

The rebuild is done: one repository on Upstox replaces `paper-trader` and `stocks_lakehouse`, which were wound down
on 1 Dec and are archived (their docs: `SHUTDOWN.md` in each). Nothing here uses their resources.

| Part | State |
|---|---|
| Intraday AI trader | Built. Rehearsals 2–4 Dec; **live paper trading from Mon 7 Dec**, auto mode on |
| Swing and long-term pools | Built. Rehearsals 2–4 Dec; live paper trading from Mon 7 Dec |
| Risk gate, fills, costs | Built. Next-bar fills with spread and slippage; Upstox's own charges |
| Shadows (about 103 strategies) | Built. Run every weekday at 16:10 on paper |
| Minute-history backfill | Done 3 Dec: 495 stocks and 21 indices, Jan 2022 – Nov 2026 |
| Backtest | First run 3 Dec: **no intraday rule holds up** after costs (the doc "Backtest 1") |
| Lakehouse and dashboard | Built. Pipelines at 20:05; dashboard published on each apply |
| Phone app | Built. Desk, pools, shadows, markets, feed, explore, scorecard, stories |
| Stories | Built 3 Dec. First reviews Sat 5 Dec; first daily stories Mon 7 Dec |
| Guardian, 13:05 and 16:55 lakehouse loads | On from the go-live merge |
| Telegram bot | Command menu and `/help` (`docs/TELEGRAM.md`) |

## 2. What comes next

| When | Step | Who |
|---|---|---|
| Sat 5 Dec | First weekly and monthly review stories | automatic |
| Sat 5 Dec, after 11:30 | **Go-live pull request** merged: rehearsal switches off, lakehouse loads, guardian and bot menu on | Claude merges; owner approves the Terraform apply |
| Sun 6 Dec (before Mon 08:40) | **Fresh start**: Actions › Fresh start, "list" then "yes" (`docs/OPERATIONS.md` §5) | owner |
| Mon 7 Dec onward | Live paper trading; watch the first 3 sessions closely | both |
| Mon 14 Dec | **New intraday rules** (12 Dec): opening list after the pre-open auction, watchlist, code's setup signals, exits chosen by the shadows, 0.5% risk; all real pools on fresh ledgers, shadows kept | automatic |
| Mid-Dec | **Review 1**: shadow stop floor or dropping tight-stop families, VIX-sized shadows, the engine's zone-less times, the backtest's findings, the entry tolerance as a share of the risk (from the cost of entering late) | owner |
| Thu 24 Dec, 21:30 | **Review 2** (moved from 18 Dec on 17 Dec, then from 26–27 Dec on 21 Dec; after the 21:15 load, and 25 Dec is a market holiday so changes first trade on 28 Dec): set one common start date for every strategy's P&L total; reconfirm the bar for real money; wire the brief and watchlist into the agents | owner |
| Early Jan, if a backtest is wanted | Run the backfill by hand (Actions › Backfill) to add December, then the backtest; its paper check gets its first shared days | owner |
| January review (date to be set) | **Does the AI add value?** The trades it took against the signals it vetoed from 28 Dec, both on the live stop floor and after charges; signals the risk gate blocked are kept apart. Taken trades are replayed the same way as the vetoed ones, so both sides are measured alike. About a month (100 or more taken trades) can show only a gap of roughly 0.2R or more. It replaces the plan to switch strategies by day type: the replay of 25 Dec found none that passes the bar | owner |
| Monthly | Review: clean-up list, docs, Field Guide, code limits | owner |

## 3. Backlog (not started)

- Swing and long-term backtests on the daily history.
- Shadows still missing data: S25 (futures open interest), L11–L14 (10 years of statements), A03 (AI exits
  matched to rule trades), S19 and S23 (chart patterns).
- The gold and silver Close to home chart on IBJA's own daily rates (skipped 3 Dec).
- Clean-up after go-live: the fresh-start workflow, the `probe-*` and other old branches (owner deletes them).

## 4. Limits we work within

- **Upstox** (per API, per user): 50 a second, 500 a minute, 2,000 per 30 minutes. One limiter in
  `core/upstox.py` paces every caller, backs off on a 429 and counts calls per API per day. Planned use stays under
  10% in market hours; backfills and fundamentals run outside them.
- **AWS free plan:** only S3, Lambda, EventBridge Scheduler, SSM, IAM and CloudWatch Logs. The owner checks the
  plan's end date and credits in Billing.
- **Databricks Free Edition:** one pipeline at a time and a daily compute quota; the dashboard queries only when
  opened.
- **GitHub:** public repo (free minutes, rulesets); scheduled workflows can run hours late, so time-critical runs
  start from the AWS kicker.
- **Claude:** the owner's subscription and its 5-hour limit, shared by the trader, councils and stories; heavy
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

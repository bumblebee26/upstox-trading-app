# Operations

*How the platform runs day to day, and what the owner does. As of 4 Dec 2026. Dummy money only.*

## 1. What runs on its own (India time)

AWS EventBridge Scheduler starts each job at a fixed IST time through the kicker Lambda (`lambdas/kicker.py`,
schedules in `infra/aws/kicker.tf`), which starts an allow-listed GitHub Actions workflow. GitHub's own cron can
run hours late, so the workflows' cron lines are only backups, and they run only inside a time window
(`scripts/claim_session.py --window`).

| Time | Schedule | Workflow → job | Writes |
|---|---|---|---|
| By hand only, before a backtest (no schedule from 18 Dec) | none (Actions › Backfill) | `backfill.yml` → `backtest/backfill.py` (works only in its windows: weekdays 00:00–08:30, 18:30–19:55, 20:30–24:00; weekends all day but Sat 10:00–11:00) | `history/`, `history/index.json` (what each file holds; a check reads only this, from 18 Dec) |
| 08:40 weekdays | `upx-morning-brief` | `nse.yml` (brief) → `trader/brief.py` | Telegram, `brief/<day>.json` |
| 08:45 weekdays | `upx-stories-morning` | `stories.yml` → `appdata/stories.py` (Sonnet) | `app/data/stories.json` |
| 08:50 Mon–Sat | `upx-lakehouse-morning` | `lakehouse.yml` (no pipeline) → app data | `app/data/desk.json` |
| 08:58 weekdays | `upx-morning-session` | `trading-session.yml` (morning) → Claude + `trader/server.py` | journal, ledger, Telegram |
| 09:05–15:55, every 10 min | `upx-live` | `live.yml` → `appdata/live.py` | `app/data/live.json` (no Databricks) |
| Every 5 min, 09:10–15:25 | guardian Lambda | `lambdas/guardian.py`: alerts on a session silent for 15 minutes; from 15:17 closes what a dead one left open | Telegram |
| Every minute | responder Lambda | `lambdas/responder.py`: answers Telegram when no session is running | state, Telegram |
| 12:27 weekdays | `upx-afternoon-session` | `trading-session.yml` (afternoon) | journal, ledger, Telegram |
| 13:05 weekdays | `upx-lakehouse-midday` | `lakehouse.yml` (trading) | lakehouse |
| 20:45 weekdays | `upx-pools-daily` | `pools.yml` → `trader/pools.py` (Opus plan from the lakehouse's candidates) | swing and long-term ledgers |
| 16:10 weekdays | `upx-shadows-daily` | `shadows.yml` → `shadows/run.py`, `shadows/daily.py` | `shadows/` |
| 16:55 weekdays | `upx-lakehouse-close` | `lakehouse.yml` (trading) | lakehouse, app data |
| 17:10 weekdays | `upx-stories-evening` | `stories.yml` (Sonnet) | `app/data/stories.json` |
| 19:30 weekdays | `upx-nse-evening` | `nse.yml` (evening) → `core/nse.py` | `nse/` |
| 20:05 weekdays | `upx-lakehouse-evening` | `lakehouse.yml` (trading, shadows, market) → pipelines, forecasts, app data, watchlist | lakehouse, `app/data/desk.json`, `brief/watchlist.json` |
| 21:15 weekdays | `upx-lakehouse-pools` | `lakehouse.yml` (trading) → the 20:45 swing and long-term decisions and fills, app data | lakehouse, `app/data/desk.json` |
| Saturday 10:15 | `upx-long-term-weekly` | `pools.yml` (long-term) | long-term ledger |
| Saturday 11:00 | `upx-stories-reviews` | `stories.yml` → weekly review; monthly (Opus) on the first Saturday of a month; quarterly in Jan, Apr, Jul, Oct | `app/data/stories.json` |
| Saturday 11:30 (every 14 days from 26 Dec) | `upx-lessons` | `lessons.yml` → `trader/lessons.py` (Opus) | `lessons/<pool>.json`, a Telegram message |

**When Databricks keeps failing (from 14 Dec, `lakehouse/guard.py`).** A quota message ("RESOURCE_EXHAUSTED",
"free daily limit") stops the day's Databricks work at once; any other failure pauses it for an hour when the
same message comes twice in a row, which skips the rest of that load only (loads are at least 70 minutes apart; from
21 Dec, after one warehouse hiccup at 08:50 kept the whole day off Databricks). While stopped, the lakehouse job still copies files to the landing volume but
starts no pipeline and runs no SQL (app data, forecasts, the pools' inputs); the app keeps its last data and the
waiting files load at the next working start. One Telegram ⚠️ when it stops; a success, the end of the hour's pause, or the next day clears it
(`lakehouse/guard.json` in the state bucket). Each pipeline retries a failed update once
(`pipelines.numUpdateRetryAttempts`, Databricks' default is 5). `brief/pools.json` is written only from that
day's lakehouse data, so old rows are never passed off as today's.

Market holidays: every trading job asks Upstox's holiday list and stops at once on a holiday.

## 2. What the owner does

1. **Merge.** Claude opens a pull request with tests (and light and dark screenshots for screen changes). Nothing
   merges until the owner says "merge".
2. **Approve infrastructure.** After a merge the Terraform workflow plans, then waits in the `infra`
   environment for the owner's Approve before it applies AWS and then Databricks.
3. **Answer Telegram.** YES/NO on proposals when auto mode is off; 👍/👎 to rate a proposal; ℹ️ for full reasons.
   Commands: `/ledger`, `/exit SYMBOL`, `/pause`, `/stop`, `/resume`, `/auto on|off`, `/help`; every command, button
   and message is in `docs/TELEGRAM.md`.
4. **Add secrets** in SSM or the GitHub environments (`docs/SETUP.md`); never in chat.
5. **Delete old branches** on GitHub when asked: Claude cannot delete branches from its session.

## 3. Alerts

- A session or pool that stops sends one Telegram line with the reason, for example
  "Claude stopped: You've hit your 5-hour limit · resets 13:10 IST" (`scripts/save_transcript.py --reason`).
- In a rehearsal (`UPX_REHEARSAL` on a workflow), each session and pool sends one "Rehearsal:" line
  (`scripts/rehearsal_report.py`); nothing else reaches the owner.
- The guardian alerts when a session goes silent for more than 15 minutes in market hours.

## 4. Claude's usage

The trading session, the quick council (replays), the pools' plan, and the stories all use the owner's Claude
subscription (no API key; the workflows remove any). They share its 5-hour limit, so:

- No councils, repo maps or other heavy Claude work between 09:00 and 15:30.
- The stories use Sonnet and run at 08:45 (before the session) and 17:10 (after the pools).
- If a session fails on the limit, the Telegram alert says when it resets; the guardian closes any
  position a dead session left open.

## 5. One-off procedures

**Go-live (4 Dec pull request, live from Mon 7 Dec).** Removed `UPX_REHEARSAL` from `trading-session.yml` and
`pools.yml` and `UPX_SHOW_REHEARSAL` from `lakehouse.yml` and `live.yml`, emptied `local.trading_off` in
`infra/aws/kicker.tf` (13:05 and 16:55 lakehouse loads on) and turned the guardian on in `infra/aws/lambdas.tf`.
Watch the first 3 live sessions closely. (The old system was wound down on 1 Dec, so there is no parallel run.)

**Fresh start (the weekend before Mon 7 Dec, after the go-live merge).** Actions › Fresh start (one-off): run with "list" first (changes
nothing), then with "yes" (`scripts/fresh_start.py`). It archives the test state (journals, ledgers, session
records, shadows, claims, rehearsals) to `archive/<day>/`, removes those files from the lakehouse landing volume,
empties the forecasts and fully refreshes `upx-trading` and `upx-shadows`. The feed, NSE and history data stay.

**Start a pool's decision by hand.** Actions › Pools › Run workflow, tick "decide now". It skips the once-a-day
claim; use it outside market hours.

**Backtest.** Actions › Backtest. Five year jobs run in parallel, then the report (summary and
`backtest/report.json`). About 25 minutes.

**Replay a day.** `python -m scripts.replay record <day>` once (needs Upstox), then
`python -m scripts.replay run <day>` offline; `tests/test_replay.py` runs the recorded 1 Dec in CI.

## 6. Reviews

Mid-Dec, Thursday 24 Dec at 21:30 (moved from 18 Dec on 17 Dec, then from 26–27 Dec on 21 Dec), then monthly. At each review:

1. List one-off jobs, dry runs and retired code to clean up; remove only what the owner picks.
2. Update the docs, including the Field Guide (`docs/FIELD_GUIDE.md`, `docs/field-guide.src.html`).
3. Decide changes to the code limits; they change only here (`docs/DECISIONS.md`).

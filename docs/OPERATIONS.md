# Operations

*How the platform runs day to day, and what the owner does. As of 4 Dec 2026. Dummy money only.*

## 1. What runs on its own (India time)

AWS EventBridge Scheduler starts each job at a fixed IST time through the kicker Lambda (`lambdas/kicker.py`,
schedules in `infra/aws/kicker.tf`), which starts an allow-listed GitHub Actions workflow. GitHub's own cron can
run hours late, so the workflows' cron lines are only backups, and they run only inside a time window
(`scripts/claim_session.py --window`).

| Time | Schedule | Workflow → job | Writes |
|---|---|---|---|
| Every hour at :30 | `upx-backfill` | `backfill.yml` → `backtest/backfill.py` (works only in its windows: weekdays 00:00–08:30, 18:30–19:55, 20:30–24:00; weekends all day but Sat 10:00–11:00) | `history/` |
| 08:40 weekdays | `upx-morning-brief` | `nse.yml` (brief) → `trader/brief.py` | Telegram, `brief/<day>.json` |
| 08:45 weekdays | `upx-stories-morning` | `stories.yml` → `appdata/stories.py` (Sonnet) | `app/data/stories.json` |
| 08:50 weekdays | `upx-lakehouse-morning` | `lakehouse.yml` (no pipeline) → app data | `app/data/desk.json` |
| 08:58 weekdays | `upx-morning-session` | `trading-session.yml` (morning) → Claude + `trader/server.py` | journal, ledger, Telegram |
| 09:05–15:55, every 10 min | `upx-live` | `live.yml` → `appdata/live.py` | `app/data/live.json`, forecasts |
| Every 5 min, 09:10–15:20 | guardian Lambda (**off until go-live**) | `lambdas/guardian.py`: alerts on a session silent for 15 minutes; from 15:12 closes what a dead one left open | Telegram |
| Every minute | responder Lambda | `lambdas/responder.py`: answers Telegram when no session is running | state, Telegram |
| 12:27 weekdays | `upx-afternoon-session` | `trading-session.yml` (afternoon) | journal, ledger, Telegram |
| 13:05 weekdays | `upx-lakehouse-midday` (**off until go-live**) | `lakehouse.yml` (trading) | lakehouse |
| 15:50 weekdays | `upx-pools-daily` | `pools.yml` → `trader/pools.py` (Opus plan + council) | swing and long-term ledgers |
| 16:10 weekdays | `upx-shadows-daily` | `shadows.yml` → `shadows/run.py`, `shadows/daily.py` | `shadows/` |
| 16:55 weekdays | `upx-lakehouse-close` (**off until go-live**) | `lakehouse.yml` (trading) | lakehouse, app data |
| 17:10 weekdays | `upx-stories-evening` | `stories.yml` (Sonnet) | `app/data/stories.json` |
| 19:30 weekdays | `upx-nse-evening` | `nse.yml` (evening) → `core/nse.py` | `nse/` |
| 20:05 weekdays | `upx-lakehouse-evening` | `lakehouse.yml` (trading, shadows, market) → pipelines, forecasts, app data, watchlist | lakehouse, `app/data/desk.json`, `brief/watchlist.json` |
| Saturday 10:15 | `upx-long-term-weekly` | `pools.yml` (long-term) | long-term ledger |
| Saturday 11:00 | `upx-stories-reviews` | `stories.yml` → weekly review; monthly (Opus) on the first Saturday of a month; quarterly in Jan, Apr, Jul, Oct | `app/data/stories.json` |

Market holidays: every trading job asks Upstox's holiday list and stops at once on a holiday.

## 2. What the owner does

1. **Merge.** Claude opens a pull request with tests (and light and dark screenshots for screen changes). Nothing
   merges until the owner says "merge".
2. **Approve infrastructure.** After a merge the Terraform workflow plans, then waits in the `infra`
   environment for the owner's Approve before it applies AWS and then Databricks.
3. **Answer Telegram.** YES/NO on proposals when auto mode is off; 👍/👎 to rate a proposal; ℹ️ for full reasons.
   Commands: `/ledger` (also `/balance`, `/status`), `/pause` (also `/stop`), `/resume`, `/auto on|off`,
   `/exit <symbol>`.
4. **Add secrets** in SSM or the GitHub environments (`docs/SETUP.md`); never in chat.
5. **Delete old branches** on GitHub when asked: Claude cannot delete branches from its session.

## 3. Alerts

- A session or pool that stops sends one Telegram line with the reason, for example
  "Claude stopped: You've hit your 5-hour limit · resets 13:10 IST" (`scripts/save_transcript.py --reason`).
- During rehearsals, each session and pool sends one "Rehearsal:" line (`scripts/rehearsal_report.py`); nothing
  else reaches the owner.
- Once live, the guardian alerts when a session goes silent for more than 15 minutes in market hours.

## 4. Claude's usage

The trading session, the quick council, the pools' plan and council, and the stories all use the owner's Claude
subscription (no API key; the workflows remove any). They share its 5-hour limit, so:

- No councils, repo maps or other heavy Claude work between 09:00 and 15:30.
- The stories use Sonnet and run at 08:45 (before the session) and 17:10 (after the pools).
- If a session fails on the limit, the Telegram alert says when it resets; the guardian (once live) closes any
  position a dead session left open.

## 5. One-off procedures

**Fresh start (Mon 7 Dec, before go-live).** Actions › Fresh start (one-off): run with "list" first (changes
nothing), then with "yes" (`scripts/fresh_start.py`). It archives the test state (journals, ledgers, session
records, shadows, claims, rehearsals) to `archive/<day>/`, removes those files from the lakehouse landing volume,
empties the forecasts and fully refreshes `upx-trading` and `upx-shadows`. The feed, NSE and history data stay.

**Go-live (after the fresh start).** One pull request: remove `UPX_REHEARSAL` from `trading-session.yml` and
`pools.yml` and `UPX_SHOW_REHEARSAL` from `lakehouse.yml` and `live.yml` (and the tests that require them), empty
`local.trading_off` in `infra/aws/kicker.tf` (13:05 and 16:55 lakehouse loads) and turn the guardian on in
`infra/aws/lambdas.tf`. Watch the first 3 live sessions closely. (The old system was wound down on 1 Dec, so
there is no parallel run with it.)

**Start a pool's decision by hand.** Actions › Pools › Run workflow, tick "decide now". It skips the once-a-day
claim; use it outside market hours.

**Backtest.** Actions › Backtest. Five year jobs run in parallel, then the report (summary and
`backtest/report.json`). About 25 minutes.

**Replay a day.** `python -m scripts.replay record <day>` once (needs Upstox), then
`python -m scripts.replay run <day>` offline; `tests/test_replay.py` runs the recorded 1 Dec in CI.

## 6. Reviews

Mid-Dec, 18 Dec, then monthly. At each review:

1. List one-off jobs, dry runs and retired code to clean up; remove only what the owner picks.
2. Update the docs, including the Field Guide (`docs/FIELD_GUIDE.md`, `docs/field-guide.src.html`).
3. Decide changes to the code limits; they change only here (`docs/DECISIONS.md`).

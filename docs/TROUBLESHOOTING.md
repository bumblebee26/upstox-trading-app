# Troubleshooting

*Problems already met on this platform, their cause and the fix. Newest first. As of 25 Dec 2026.*

| Symptom | Cause | Fix (where) |
|---|---|---|
| The Scorecard showed a trade taken on a day it wasn't, and old veto results after they were replayed (28 Dec) | A signal's id had the stock and time but no date, so 8 ids came on two days; and two copies of an event in one file had the same file time | Ids carry the date from 29 Dec; `silver.trade_events` keeps the last written copy per day, and `gold.review_log` joins by day and id |
| No job started all morning; the kicker's log said "Bad credentials" (28 Dec) | The GitHub token that starts the jobs had expired | Regenerate it and save it in Parameter Store; a Telegram line now warns from 7 days before (`scripts/check_tokens.py`) |
| Markets showed 25 Dec, a holiday, with 24 Dec's prices | NSE served the last session's files again and the evening job saved them as the day's own | A file for another day is refused (`core/nse.py`); the extra day is left out in `pipeline/market/silver.py` |
| The Scorecard said the vetoes saved 272R | The replays of 14–24 Dec used the setup's narrow stop | Only replays on the real stop count, from 28 Dec (`pipeline/trading/gold.py` `review_log`) |
| `/drop` did nothing, and later commands went unanswered (26 Dec) | The bot could read the lessons file but not write it; the crash made it try the same message again every minute | The bot may now write `lessons/` (`infra/aws/lambdas.tf`), and a failing command is reported and passed over (`trader/engine.py`) |
| The first lessons run stopped with "Argument list too long" (26 Dec) | Two weeks of cases went to Claude as one command argument, which Linux caps at 128 KB | The prompt goes in on standard input (`trader/claude.py`), and a failed run now sends a Telegram alert |
| The brief never showed "Results today" | NSE's live calendar starts at tomorrow | It reads the calendar saved the evening before (`core/nse.py` `results_due`, PR #134) |
| One trade read as +47R in the review log | R was measured on the setup's narrow stop, not the wider stop the trade really had | The review log and the lessons use the cost-floor stop (`pipeline/trading/gold.py`, `trader/lessons.py`, PR #131) |
| Databricks stayed off all day after one failure | The guard treated any repeated failure like the daily quota | Only the quota stops the day; anything else pauses an hour (`lakehouse/guard.py`, PR #116) |
| The app sat on the loading screen | The 4.3 MB data file was sent uncompressed and stalled | Sent compressed; a phone with a saved copy shows it after 20 seconds (PRs #115, #117) |
| The S3 bill was $19 in December | An hourly check downloaded every history file (246 GB) | A small index is read instead, and the backfill runs only by hand (`backtest/backfill.py`) |
| The backtest report says "no days to compare" with the paper shadows | The minute history runs to the last full month; the paper shadows started 1 Dec | Expected until the backfill adds December (early January); the report now says so (PR #74) |
| A fill says "live quote (the next bar wasn't out yet)" | Upstox publishes a 1-minute bar only once it has finished | The engine looks again after the bar ends before falling back (`trader/engine.py`, PR #71) |
| The brief said Nifty moved "on 3 Dec" and showed no stocks to watch | Before 09:15 Upstox stamps the index quote with today's time; the watchlist looked older than that date and was dropped | The brief dates the move by the last NSE trading day (`trader/brief.py` `last_session`, PR #71) |
| Long-term made no buys ("no prices to set a stop") | The long-term pool sent the AI only ratios, no prices | Daily prices for its 10 picks and holdings (`trader/pools.py`, PR #69) |
| Swing dropped all buys: "the chair gave no valid plan" | The chair's answer was not saved, so the cause was unknown | The chair's answer or error is now saved with each decision (`trader/llm_council.py`, PR #68) |
| A session or pool stops with no reason in the alert | Claude's 5-hour usage limit; the alert didn't say | The alert now gives the reason and the reset time in IST (`scripts/save_transcript.py`, PR #67). Keep heavy Claude work out of market hours |
| Replays and backtests looked worse than live | The offline cost formula used 0.1% brokerage and an old exchange rate | Matched to Upstox's real replies (`core/costs.py`, PR #70) |
| Live forecasts crashed | A time without a zone compared with one that had a zone | All times carry `+05:30` (PR #64) |
| Feed times 5.5 hours off; decision times in UTC | Telegram's reply time and the journal's `written_at` were UTC | Stored with the IST zone; silver converts old rows (PR #62) |
| The kicker refused `live.yml` or `backfill.yml` | They were scheduled but not on the kicker's allow-list | Added; a test fails if a scheduled workflow is not allowed (`lambdas/kicker.py`, PR #60) |
| The published dashboard didn't change after an apply | Terraform updates the draft only | `terraform.yml` publishes after each apply (PR #61) |
| Dashboard: "This dashboard has no pages" | `file_path` sent no content | `serialized_dashboard = file(...)` in `infra/databricks/main.tf` (PR #55) |
| The same deal printed twice in the brief | Bulk and block deals overlap | Deduplicated (`trader/brief.py` `_deals`) |
| ETFs in the watchlist | The watchlist used every NSE symbol | Nifty 500 members only |

## General checks

1. **A job didn't run.** Actions tab: did the workflow start? If not, look at the kicker's CloudWatch log
   (`/aws/lambda/upx-kicker`): an unknown workflow or a GitHub token problem shows there.
2. **A job ran but did nothing.** It may have been outside its window, a holiday, or already claimed for the day
   (`claims/`). The log's first lines say which.
3. **A job failed.** The Telegram alert carries the reason; the Actions log has the detail.
4. **The app shows old numbers.** Check `failed` in `app/data/desk.json` (the app shows a note) and the last
   `lakehouse.yml` run.
5. **Terraform waits.** It is waiting for the owner's Approve in the `infra` environment.

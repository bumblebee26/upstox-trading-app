# Data model

*Where every piece of data lives, who writes it and who reads it. As of 25 Dec 2026. Dummy money only.*

There are three stores. **The S3 state bucket is the truth**; Databricks and the app read copies of it.

```
 jobs (GitHub Actions, Lambdas) ──write──► S3 state bucket ──lakehouse/sync.py──► Databricks landing volume
                                              │                                      │ bronze → silver → gold
                                              │ appdata/live.py (every 10 min)       │ appdata/export.py
                                              ▼                                      ▼
                                         S3 app bucket ◄────────────────────────────┘
                                              │ lambdas/app_web.py
                                              ▼
                                          phone app
```

## 1. State bucket `upx-state-<account>` (`core/storage.py`)

Every job reads and writes through `core/storage.py` (`get_json`, `put_json`, `backend()`), on S3 in the cloud and
a local folder (`UPX_DATA_DIR`) in tests. Versioned and private (`infra/modules/secure_bucket`).

| Prefix | What | Written by | Read by |
|---|---|---|---|
| `state/<pool>.json` | Each real pool's ledger: cash, positions, pending orders, settings (`auto`) | `trader/engine.py`, `trader/pools.py`, `lambdas/responder.py` | the trader, the app, the lakehouse |
| `state/heartbeat-intraday.json` | The session's last sign of life | the session | the guardian and responder |
| `lessons/<pool>.json` | The pool's lessons (id, setup, condition, what to do, evidence, end date, score) and the dropped ones | `trader/lessons.py` every 14 days; `/drop` | the session (`start_day`, `scan_setups`), the pools' plan |
| `journal/<day>[-<pool>].jsonl` | Every event: screen, review, fill, stop, exit, decision, with its facts | `core/journal.py` | the lakehouse, `scripts/replay.py` |
| `feed/<day>.jsonl` | Every Telegram message sent | `trader/telegram.py` | the app's Feed tab, the lakehouse |
| `transcripts/` | Each session's full record (every tool call) | `scripts/save_transcript.py` | review of a day |
| `claims/` | Once-a-day markers, so a late backup start never runs twice | `scripts/claim_session.py` | the workflows |
| `shadows/` | Shadow ledgers, intraday trades per day, families, luck lines, fundamentals | `shadows/run.py`, `shadows/daily.py` | the lakehouse, the backtest's paper check |
| `brief/<day>.json`, `brief/watchlist.json`, `brief/pools.json` | The morning brief's numbers; the watchlist (top 10 of the Nifty 500); the pools' inputs from the lakehouse | `trader/brief.py`, `appdata/export.py` | the stories, the app, the pools |
| `nse/` | NSE evening files: delivery bhavcopy, bulk and block deals, filings, results calendar | `core/nse.py` (`nse.yml`) | the lakehouse, the shadows, the brief and the intraday AI's notes |
| `history/minutes/<year>/<symbol>.json.gz` | 1-minute candles, Jan 2022 to the last full month, today's Nifty 500 and 21 indices | `backtest/backfill.py` | `backtest/run.py` |
| `history/daily/`, `history/markets/`, `history/indices/` | Daily history; the market values book for the app | backfill, `appdata/markets.py` | the app, the backtest |
| `backtest/results/<year>.json.gz`, `backtest/report.json` | Per-rule, per-day backtest results and the report | `backtest/run.py` | the owner |
| `guardian/` | The guardian's notes | `lambdas/guardian.py` | itself |
| `rehearsal/` | Only in a rehearsal: the same layout for rehearsal sessions and pools; Telegram under `rehearsal/telegram-log/` | every trading job with `UPX_REHEARSAL` | the app and lakehouse with `UPX_SHOW_REHEARSAL` |
| `archive/<day>/` | The ledgers and records set aside by the resets of 6 and 12 Dec | – | nobody (kept) |

## 2. Databricks catalog `upx` (`pipeline/`, `lakehouse/`)

`lakehouse/sync.py` copies the state bucket into the landing volume `/Volumes/upx/bronze/landing/<source>/` as
JSON lines (only files that changed), then starts the pipeline a kicker start names. Free Edition: one pipeline at
a time and a daily compute quota.

| Pipeline | Bronze (raw) | Silver (clean) | Gold (what the app and dashboard read) |
|---|---|---|---|
| `upx-trading` | `journal_raw`, `pools_raw`, `feed_raw` | `trade_events`, `trades`, `pool_days`, `feed` | `trading_daily`, `track_record`, `trading_by_setup`, `your_calls`, `trade_timeline`, `review_log` |
| `upx-shadows` | `shadow_trades_raw`, `shadow_status_raw`, `shadow_ledgers_raw` | `shadow_trades`, `shadow_status`, `shadow_ledgers` | `shadow_scoreboard`, `shadow_values` |
| `upx-market` | `nse_bhav_raw`, `nse_deals_raw`, `nse_filings_raw`, `nse_calendar_raw`, `hist_*_raw` | `nse_eq_daily`, `nse_index_daily`, `us_daily`, `deals`, `filings`, `board_meetings` | `deals_board`, `data_freshness`, `watchlist` |

`pool_days` has two figures per pool and day: `balance` changes only when something is sold; `value` (swing and
long-term, from 9 Dec) adds the holdings at that day's close, saved by the pools job (20:45 from 14 Dec). The app shows `value`
where there is one, so the real pool and the shadows (also valued at the close) compare like for like.

Also in gold: `forecasts` (one row per forecast step) and the view `forecast_points` (each step against the
actual price), written by `appdata/forecast.py` at 20:05.

The history volume `/Volumes/upx/bronze/history/` holds the old lakehouse's NSE and US files, copied once on
27 Nov 2026 and loaded by `upx-market`.

**Times:** all three pipelines at 20:05 IST; `upx-trading` also at 13:05, 16:55 and 21:15. The
08:50 start (Monday to Saturday) only rebuilds the app's data; the Saturday one picks up Friday's US close.

## 3. App bucket `upx-app-<account>` (`appdata/`)

| File | What | Written | By |
|---|---|---|---|
| `app/index.html` (+ icon, manifest) | The whole phone app | each Terraform apply | `infra/aws/app.tf` |
| `app/data/desk.json` | Every dataset the app shows (one per `appdata/queries/*.sql`), market values, pools, Close to home, World vs India, today's feed | 08:50 (Mon–Sat), 13:05, 16:55, 20:05 and 21:15 | `appdata/export.py` |
| `app/data/forecast_lines.json`, `shadow_trades.json`, `deals.json` | The three biggest lists, loaded when their page opens | with `desk.json` | `appdata/export.py` |
| `app/data/live.json` | Index values, the intraday pool, today's events and feed | every 10 min, 09:05–15:55 | `appdata/live.py` |
| `app/data/stocks.json` | Every NSE stock for Explore and search | once a day | `appdata/export.py` |
| `app/data/stories.json` | Today's stories and the latest reviews | 08:45, 17:10, Saturday 11:00 | `appdata/stories.py` |

The app's 23 datasets (`appdata/queries/`): by_setup, data_freshness, deals, decisions, eq_day, feed,
filings, forecast_check, forecast_lines, forecast_prices, forecast_trades, pool_days, review_log, shadow_board,
shadow_holdings, shadow_intraday, shadow_trades, shadow_values, timeline, trades, trading_daily, watchlist, your_calls. The Databricks dashboard
(`appdata/dashboard.py`) reads the same queries, so the app and dashboard always agree.

## 4. Secrets (SSM Parameter Store, `/upx/`)

`/upx/upstox-analytics-token` (read-only), `/upx/telegram-bot-token`, `/upx/telegram-chat-id`,
`/upx/github-dispatch-token` (the kicker), `/upx/massive-api-key` (US prices). The owner adds them; they never
appear in code or chat. GitHub secrets are listed in `docs/SETUP.md`. `tokens/claude.json` in the state bucket keeps a
fingerprint of the Claude token and the day it was first seen, never the token.

## 5. Times

Code writes India time with its zone (`+05:30`); old journal rows without a zone are UTC and silver converts them.
The engine still writes some zone-less IST `at` times.

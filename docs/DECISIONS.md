# Decision register

*Every owner decision the platform runs on, newest first, with where the code applies it. Code limits change
only at reviews. As of 4 Dec 2026. Dummy money only; nothing here is investment advice.*

| Date | Decision | Where it lives |
|---|---|---|
| 14 Dec | Forecasts only for intraday trades actually taken (not vetoed or expired signals), made once at 20:05; the live job no longer uses Databricks and the Telegram forecast line is gone. Reason: the Databricks free daily compute ran out on 14 Dec, after every signal became a review and the live job re-sent failed forecasts every 10 minutes | `appdata/live.py`, `appdata/forecast.py`, `live.yml` |
| 14 Dec | A signal's first stop is moved out to the cost floor when closer (costs at most 20% of the risk), sizing from it, so the loss stays 0.5%; this sets a new trade's stop and never moves an open one. The live stop then differs from the shadows' bar stop; the shadows' pass bar counts R before costs (for the 18 Dec review). The day report waits for 15:15. `silver.trades` renamed its joined columns after the 13:05 load failed on an ambiguous `setup` | `trader/risk.py`, `trader/engine.py`, `pipeline/trading/silver.py` |
| 13 Dec | App and dashboard cleaned for the new rules: removed Council test, News breakouts, the screen's "Stocks in play" and the Council step; Reviewed trades shows setup, exit rule, taken or vetoed with the fact (vetoes replayed with their own exit rule); added the exit rules this week and Lessons in force; TFeed grouped by message start with replies under their trade; the Full reasons button works for placed trades | `app/index.html`, `appdata/queries/`, `pipeline/trading/gold.py`, `shadows/run.py`, `trader/engine.py` |
| 13 Dec | The trader learns every two weeks (from 26 Dec): Claude writes up to 5 lessons a pool from its last 14 days. A lesson needs 5+ trades, lasts 6 weeks unless found again, is scored on what its vetoes stopped (dropped if they keep stopping winners) and never changes code limits; `/lessons` and `/drop` on Telegram | `trader/lessons.py`, `lessons.yml`, `infra/aws/kicker.tf` |
| 13 Dec | Swing and long-term without the council, from Mon 14 Dec: candidates picked on fundamentals and news from the lakehouse (gold watchlist, deals, filings, results dates; `brief/pools.json`) and Upstox (news, key ratios, balance sheet); swing drops loss-makers and companies with total liabilities 2x equity or more (owner agreed "debt to equity under 1"; Upstox has no debt line, so payables count too, hence 2); each buy names a fundamental and a news fact, and the stock needs one on record. The daily run moves from 15:50 to 20:45 so it uses the same day's lakehouse data (the app shows the day's fills from the 08:50 update) | `trader/pools.py`, `appdata/export.py`, `infra/aws/kicker.tf` |
| 12 Dec | New intraday rules from Mon 14 Dec, outside a review (owner: "start with all the changes in a go"). The list is built after NSE's pre-open auction (09:13; order entry closes at random 9:08–9:10, matching to 9:12) and again at 09:30, 10:30 and 12:30, by gap, pre-open volume, overnight news, relative volume, the move from the open, VWAP side and strength against the sector; loss-making companies dropped. Claude picks a watchlist with reasons; code scans the shadows' four core setups (E02, E04, E05, E09) on every 5-minute close; Claude takes a signal or vetoes it naming a fact (no council). Risk 0.5% a trade, flat (not VIX-scaled). Exits per setup from the shadows each Friday (X3, X4, X5 or X7 with 30+ trades; X4 until then), run by code every minute | `trader/engine.py`, `trader/screen.py`, `trader/exits.py`, `trader/risk.py`, `shadows/run.py`, the playbook, `prompts/session.md` |
| 12 Dec | The stop loss stays (owner asked whether the AI may skip it when a rise is expected; argued against: it breaks the 0.5% sizing and loss limits, and is the disposition effect). Tested instead as shadows X8 (stop on a 5-minute close, hard stop 1.5x, sized from the hard stop) and X9 (early exit on weakness); live only after the pass bar | `shadows/sim.py`, `docs/STRATEGIES.md` |
| 12 Dec | Real pools reset (intraday, swing, long-term) to fresh ledgers; shadows kept. Archived under `archive/2026-12-12/` | `scripts/fresh_start.py --real-only` |
| 11 Dec | The minute-history backfill starts only on the 1st–3rd of each month (it adds a month once it has ended; hourly no-change checks took about 18 minutes each) | `infra/aws/kicker.tf` |
| 10 Dec | After 4 days with no trades (bars of 51–58% from tight stops): stops at real levels, targets of 2R or more, costs at most 20% of the risk (playbook; get_facts shows the tightest such stop); every review and what it led to is logged (`gold.review_log`, Scorecard "Reviewed trades", the 16:10 run log) for the weekend review | the playbook, `trader/risk.py` (`min_stop_pct`), `trader/engine.py`, `shadows/run.py`, `pipeline/trading/gold.py` |
| 8 Dec | Swing and long-term show their value with holdings at the day's close, not only closed trades, so the real pool compares with the shadows like for like | `trader/pools.py`, `lakehouse/sync.py`, `silver.pool_days`, `app/index.html` |
| 8 Dec | After 2 days with no trades (4 council reviews at 41–46%, all skipped as "under 50%"): council members give the chance the target is hit before the stop; the base rate counts only after 10 trades of a setup; each review returns its break-even win rate (reward:risk counted at most 2.5) and the take-from bar 5 points above; the skeptic has no separate veto; skipped reviews are replayed at 16:10 (council review, 8 Dec) | `trader/council.py`, `trader/engine.py`, `trader/risk.py`, `shadows/run.py`, the playbook |
| 7 Dec | NSE's new hours (closing auction 15:30–15:40) and Upstox's 15:20 intraday square-off: the pool squares off at 15:15 (was 15:10), the guardian closes from 15:17, shadows close at 15:15, the live app file runs to 15:55. Owner: apply now, not at a review. The ☀️ line is sent once a day | `trader/engine.py`, `lambdas/guardian.py`, `shadows/sim.py`, `appdata/live.py` |
| 4 Dec | Live paper trading from Mon 7 Dec: rehearsal switches off, all pools reset by the fresh start, Claude trades with auto mode on (the default); 13:05 and 16:55 lakehouse loads and the guardian on | `trading-session.yml`, `pools.yml`, `infra/aws/kicker.tf`, `infra/aws/lambdas.tf` |
| 4 Dec | Telegram command menu with only this repo's commands, plus `/help` | `trader/telegram.py` (`COMMANDS`), `docs/TELEGRAM.md` |
| 4 Dec | The AI names each intraday trade's setup from the playbook's list (details go in its reasons). No fill-method shadow (council, 4 Dec): the old fill is unattainable; each fill instead saves what entering late cost as a share of the risk, for the mid-Dec review | `trader/engine.py` (`SETUPS`), `trader/server.py` |
| 4 Dec | Docs rebuilt as a set (goal, plan, architecture, trading, data model, operations, setup, troubleshooting, this register); REBUILD_PLAN retired | `docs/` |
| 3 Dec | Stories on the app's logo, written by Claude from the data, never in market hours; daily stories last until midnight, each review until the next of its kind | `appdata/stories.py`, `stories.yml` |
| 3 Dec | Keep Upstox's real charges as the cost source (compared with Groww: within ₹12 a trade) | `core/costs.py` |
| 3 Dec | Opening screen only when the app opens; pull-down refreshes in place; flags on World vs India; step times per trade | `app/index.html` |
| 3 Dec | Gold and silver chart fix skipped for now | – |
| 2 Dec | Start the swing and long-term rehearsal ledgers with a one-off "decide now" run; they reset at the fresh start | `trader/pools.py` |
| 2 Dec | No backup AI trader (no second provider) | – |
| 2 Dec | Keep market hours light: no councils or repo maps 09:00–15:30 | `docs/OPERATIONS.md` |
| 2 Dec | Fills at the next 1-minute bar's open plus half the spread and 0.05% slippage; missed if more than 0.3% off or past the stop (LinkedIn review) | `trader/engine.py`, `trader/risk.py` |
| 2 Dec | Shadows record each trade's cost share and whether the real gate would allow it; decisions on tight-stop shadows deferred to the mid-Dec review | `shadows/sim.py` |
| 2 Dec | The backtest must reproduce the paper shadows on shared days to be trusted | `backtest/run.py` |
| 2 Dec | The morning brief and watchlist reach the trading agents only from the 18 Dec review | – |
| 2 Dec | The app's Desk stays fixed; Intraday, Swing, Long and Shadows sit behind a ‹ › switch; VIX mood on the top bar | `app/index.html` |
| 1 Dec | Plan B: sessions and pools run as rehearsals until the fresh start (Mon 7 Dec); nothing real is written | `UPX_REHEARSAL`, `core/storage.py` |
| 1 Dec | While trading is off, two lakehouse starts a day (08:50 app only, 20:05 everything) | `infra/aws/kicker.tf` |
| 27 Nov | Trading off until go-live after the first live day's problems; build and test everything first | `docs/PLAN.md` |
| 27 Nov | Sources: Upstox for Nifty 50, Sensex and India VIX; IBJA for gold and silver | `appdata/markets.py` |
| 27 Nov | History kept as files, never tables: NSE bhavcopy, delivery and indices from 2019, US daily from Nov 2024 | `infra/databricks/main.tf` (history volume) |
| 26 Nov | One repository replaces `paper-trader` and `stocks_lakehouse`, with Upstox as the data source; nothing shared with the old resources | `scripts/check_isolation.py` |
| 26 Nov | The AI decides; code guards the money. All three real pools in auto mode on fresh ledgers (₹40,000, ₹60,000, ₹1,00,000) | `trader/risk.py` |
| 26 Nov | Hard limits in code: 1% risk per intraday trade (VIX-scaled), 4R daily limit, 8R weekly brake, entry window 09:30–14:30, 15:10 square-off (15:15 from 7 Dec); the AI may never widen a stop | `trader/risk.py`, `docs/TRADING.md` |
| 26 Nov | About 60 intraday, 25 swing and 18 long-term shadow strategies, listed before any was built; NIFTYBEES as the benchmark, never as parking | `docs/STRATEGIES.md` |
| 26 Nov | Price forecasts are for comparison only: nothing under `trader/` or `shadows/` reads them | `tests/test_forecast.py` |
| 26 Nov | Stay on free plans: AWS free plan, Databricks Free Edition, public GitHub repo | `docs/SETUP.md` |
| 23 Nov | The bar for real money (carried from the old system; reconfirm at the 18 Dec review) | `docs/GOAL.md` |

**Open for the mid-Dec review:** a 0.75% stop floor or dropping the tight-stop shadow families; VIX-sized
shadows; the engine's remaining zone-less times; the backtest's findings (no intraday rule holds up);
whether the 0.3% entry tolerance should be a share of the risk instead, and whether the cost check should count the
wait for the next candle (from "Cost of entering late"). Cleanup candidates after the 12 Dec rules: the quick
council (`trader/council.py`), `review_trade` (kept for `scripts/replay.py`), `Engine.screen`, the council cards on
the Scorecard, the one-off Fresh start workflow and script.

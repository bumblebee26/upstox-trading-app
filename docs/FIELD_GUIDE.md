# Stocks Platform Field Guide

The AI decides; code guards the money. This is a paper-trading platform for NSE stocks: **dummy money only, no
broker link, never investment advice.** It tests whether any way of trading makes money after all costs.

This guide is the one-page tour of the whole system. A visual version with diagrams is
[`field-guide.html`](field-guide.html) (download it and open it in a browser; its source is `field-guide.src.html`).
Each section has a detailed page: [GOAL.md](GOAL.md), [PLAN.md](PLAN.md), [ARCHITECTURE.md](ARCHITECTURE.md),
[TRADING.md](TRADING.md), [DATA_MODEL.md](DATA_MODEL.md), [OPERATIONS.md](OPERATIONS.md), [SETUP.md](SETUP.md),
[TROUBLESHOOTING.md](TROUBLESHOOTING.md), [DECISIONS.md](DECISIONS.md), [STRATEGIES.md](STRATEGIES.md) (every
shadow rule) and [APP.md](APP.md) (the phone app). Updated after every review (CLAUDE.md); last updated
25 Dec 2026, after review 2.

## 1. The whole system

```
                                                    ┌──────────┐
                                                    │ Telegram │  you approve, rate, ask
                                                    └────▲─────┘
                                                         │ reports
┌────────┐ facts  ┌───────────┐ proposes ┌───────────┐ allows ┌───────────────┐
│ Upstox │───────►│ AI trader │─────────►│ Risk gate │───────►│ Paper ledgers │  S3 state bucket
└───┬────┘        └───────────┘          └───────────┘        └───────┬───────┘
    │ candles                                                         │ syncs
┌───▼──────────┐  paper trades                                ┌───────▼───────┐
│ Rule shadows │─────────────────────────────────────────────►│  Lakehouse    │  + NSE files
└──────────────┘                                              └───────┬───────┘
                                                                      │ exports
                                                              ┌───────▼───────┐
                                                              │ Phone app     │  + Databricks dashboard
                                                              └───────────────┘
```

- Every AI order passes the risk gate in code (`trader/risk.py`) before it touches a ledger.
- The rule-based shadows never touch a real ledger.
- Prices come from Upstox with a read-only token; NSE files (bhavcopy, delivery, deals) arrive every evening.

## 2. A weekday, India time

AWS EventBridge starts each job at a fixed IST time through the kicker Lambda (`infra/aws/kicker.tf`), because
GitHub's own schedules can run hours late. 17 schedules in all.

| Time (IST) | Job |
|---|---|
| 08:40 | Morning brief to Telegram: market, overnight, today, stocks to watch, read |
| 08:45 | Morning stories, written by Claude (Sonnet) |
| 08:50 | App data rebuilt from the lakehouse (also Saturday, for Friday's US close) |
| **08:58** | **Morning trading session: the AI trades intraday until the 12:25 candle** |
| 09:05–15:55 | Live app file, every 10 minutes (no Databricks) |
| **12:27** | **Afternoon session: trades until 15:15, then square-off and the day report** |
| 13:05 | Lakehouse trading load |
| 16:10 | Shadows: every rule strategy on the day's data, and a replay of every signal the AI took or vetoed |
| 16:55 | Lakehouse trading load |
| 17:10 | Evening stories |
| 19:30 | NSE evening files |
| 20:05 | Lakehouse full load, price forecasts, app data, watchlist |
| 20:45 | Swing and long-term pools: fill yesterday's decisions, fire stops, decide |
| 21:15 | Lakehouse trading load, so the app shows those decisions |
| Saturday 10:15 | Long-term weekly decision |
| Saturday 11:00 | Weekly review stories (monthly and quarterly on the first Saturday after a month or quarter ends) |
| Saturday 11:30 | Lessons, every 14 days from 26 Dec |

## 3. The three paper pools

Limits are in `trader/risk.py` (`POOLS`) and change only at a review.

| Limit | Intraday | Swing | Long-term |
|---|---|---|---|
| Capital | ₹40,000 | ₹60,000 | ₹1,00,000 |
| Risk per trade | 0.5% | 2% | by size; −25% floor |
| Most open at once | 5 | 7 | 10 |
| Largest position | 30% | 25% | 15% |
| Leverage, shorts | 5×, yes | 1×, no | 1×, no |
| When it decides | every 5-minute candle | daily at 20:45 | Saturdays, or on news |

- Intraday also has: entries 09:30–14:30, 10 trades a day, 1 open position per sector, a 4R daily loss limit, an
  8R weekly brake, a 30-minute cool-off after 3 losses, and reward at least 1.5× risk.
- All pools: price at least ₹50; costs at most 30% of the risk; 0.05% slippage.
- Quantity comes from the stop, so every trade risks the same rupees. A gate refusal is final.
- The AI may tighten or trail a stop, never widen it.

## 4. One intraday trade, step by step (from 14 Dec)

1. **Opening list.** `build_list` after NSE's pre-open auction (09:13), again at 09:30, 10:30 and 12:30: gap,
   pre-open volume, news, relative volume, move from the open, VWAP side, strength against the sector; no
   loss-making companies. Each row says if results are due today and who made a big deal in the last session.
2. **Watchlist.** The AI picks up to 20 with a reason each (`set_watchlist`).
3. **Signals.** Code scans four core setups on every 5-minute close (`scan_setups`), the same code as the shadows.
4. **Take or veto.** `take_signal` moves a stop that is too tight for the costs out to the cost floor (about 1.4% from
   the entry), passes the risk gate (0.5% risk) and fills at the next 1-minute bar's open plus
   half the spread and 0.05% slippage; `veto_signal` must name a fact.
5. **Exit rule.** Code runs the setup's exit every minute: X4 (stop to breakeven at +1R, target 2R) until a setup has 30
   shadow trades on the live cost floor; then each Friday the shadows choose.
6. **Exit.** At the rule's exit, an AI exit, or the automatic 15:15 square-off.

Every step is saved in the journal with its facts, so a day can be replayed (`scripts/replay.py`). The AI's rules
for a session are in `prompts/session.md` and the playbook in `.claude/skills/intraday-playbook/SKILL.md`.

Swing and long-term work on a daily rhythm (`trader/pools.py`): at 20:45 they fill yesterday's decisions at
today's open, fire stops on the close, then ask Claude for a plan from up to 10 candidates picked on fundamentals
and news (the lakehouse's watchlist, deals, filings and results dates). Every buy names a fundamental fact and a
news fact. A long-term buy also needs 200 days of prices and no downtrend, and may not rest on a coming event.

Every two weeks (from 26 Dec) the trader learns from its own trades: Claude reads each pool's last 14 days and
writes up to 5 lessons, each backed by at least 5 trades. Signals and plans carry them; one that keeps stopping
winners is dropped, and `/drop` removes one by hand.

## 5. Shadows and backtests

- 82 intraday, 31 swing and 13 long-term rule strategies (`docs/STRATEGIES.md`, `shadows/`). They trade
  paper money every day with the same costs and limits as the real pools. No Claude calls.
- Benchmarks: NIFTYBEES buy-and-hold and a monthly SIP for swing and long-term.
- Each shadow trade records its cost share and whether the real gate would have allowed it (`gate_ok`).
- The backtest (`backtest/run.py`, Actions › Backtest) runs every intraday rule on the 2022–26 minute history:
  train 2022–24, check 2025–26. A rule "holds up" when both periods show an edge on at least 30 trades each.
- The backtest also ranks every rule on 8 day types (gap and trend, calm or nervous).
- The backtest must reproduce the paper shadows on the days both cover, or its results are not trusted.

## 6. What we know so far (review 2, 25 Dec)

- **Real intraday trades, 14–24 Dec:** 59 trades, +₹955 after charges, 39% winners. Charges took ₹1,194 of the ₹2,150
  made before them (56%). Too few trades to tell skill from luck.
- **Backtest, 2022 to Nov 2026:** 0 of 82 rules hold up in both periods, and none passes the bar on any of 8 day types.
  The four live setups lost 0.16R to 0.22R a trade in 2025–26.
- **Real money stays off.** The bar in [GOAL.md](GOAL.md) is not met.
- **January's question:** do the trades the AI takes do better than the signals it vetoes? Both are replayed the same way
  from 28 Dec. A month can show only a gap of about 0.2R or more.

## 7. Where things live

| Place | What is there |
|---|---|
| State bucket `upx-state-…` | `state/` ledgers and settings · `journal/` every event · `shadows/` · `brief/` briefs and watchlist · `feed/` every Telegram message · `history/` minute history · `rehearsal/` copies, only in a rehearsal |
| Databricks catalog `upx` | 3 pipelines (trading, shadows, market): bronze (raw) → silver (clean) → gold (views for the app and dashboard), plus `gold.watchlist` and `gold.forecasts`. Free Edition: one pipeline at a time |
| App bucket `upx-app-…` | `app/index.html` (the whole app) · `app/data/desk.json` nightly · `app/data/live.json` every 10 minutes · `app/data/stories.json` · served by the `app_web` Lambda URL |
| SSM `/upx/` | Tokens and keys (the owner adds secrets; never in chat or code) |

## 8. Map of the repo

Nine layers (tests left out). `core/` imports nothing of ours; the trader shares its setup scan with the shadows; the app
data, Lambdas and scripts sit on top.

| Folder | What it does | Start reading at |
|---|---|---|
| `core/` (10 files) | Storage, the Upstox client and its rate limiter, HTTP, secrets, journal, costs, indicators, NSE files | `storage.py`, `upstox.py` |
| `trader/` (16) | The AI trader: MCP tools, engine, exit rules, risk gate, ledger, pools, lessons, brief, Telegram | `server.py` → `engine.py` → `risk.py` |
| `shadows/`, `backtest/` (14) | Rule strategies, their simulator, the minute backfill and the backtest | `rules.py`, `run.py` |
| `pipeline/`, `lakehouse/` (13) | Databricks bronze, silver and gold pipelines, and the sync that starts them | `lakehouse/sync.py` |
| `appdata/` (33) | The app's data files, forecasts, the Databricks dashboard, the stories, 23 SQL queries | `export.py`, `live.py` |
| `app/`, `lambdas/` (8) | The one-file phone app; the kicker, app server, Telegram responder and guardian Lambdas | `app/index.html`, `kicker.py` |
| `scripts/` (6) | Isolation check, session claim, transcripts, replay, rehearsal report | `check_isolation.py` |
| `infra/`, `.github/` (27) | Terraform for AWS and Databricks; 12 GitHub workflows | `infra/aws/kicker.tf` |
| `docs/`, root | This guide, the plan, the strategy catalog, the app guide, Claude's rules | `README.md` |

## 9. Running it

1. **Merges.** Claude opens a pull request with tests and, for screen changes, light and dark screenshots. Nothing
   merges until the owner says "merge".
2. **Terraform.** After a merge, the Terraform workflow waits for the owner's approval on the `infra` environment.
3. **Telegram.** 👍/👎 to rate a trade (open 24 hours), EXIT to close, ℹ️ for full reasons; YES/NO when auto mode is off.
   `/ledger`, `/exit`, `/pause`, `/stop`, `/resume`, `/auto`, `/lessons`, `/drop` and `/help` work at any time (the menu shows on "/"); see
   [TELEGRAM.md](TELEGRAM.md).
4. **Failure alerts.** A stopped session or pool sends a Telegram line with the reason, for example Claude's usage
   limit and when it resets (IST).
5. **Claude's usage.** The trader, the pools' plan, the lessons and the stories share the owner's subscription and its 5-hour
   limit. Keep heavy Claude work (such as repo maps) out of 09:00–15:30.
6. **Reviews** (monthly; the next in January): a clean-up list, the docs, and this field guide. Code limits change only then.

## 10. Safety rails

| Rail | How |
|---|---|
| Dummy money only | No broker, bank or demat link; the Upstox token is read-only |
| Stops never widen | The risk gate raises an error on any wider stop |
| A session that dies | The guardian alerts after 15 minutes of silence and closes its positions from 15:17 |
| Isolation | Only `upx-` resources; `scripts/check_isolation.py` in CI fails on any old-repo resource |
| Rehearsal switch | `UPX_REHEARSAL` on a workflow: real AI and prices, every write under `rehearsal/`, Telegram kept in a log |
| Free plans | AWS free plan, Databricks Free Edition, public GitHub repo |

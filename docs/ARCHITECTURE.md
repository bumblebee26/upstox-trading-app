# Architecture

*How the code and the cloud pieces fit together. As of 25 Dec 2026, from the code (tests left out). Diagrams: [architecture.html](architecture.html) (download and open in a browser)
and the Field Guide. Dummy money only.*

## 1. The runtime: who starts what

```
 EventBridge Scheduler (17 schedules, IST)
        │ invokes
        ▼
 Lambda upx-kicker ──dispatches──► GitHub Actions workflow (environment "trading")
                                        │ runs python -m <module>
                                        ▼
 Upstox API (read-only) ◄──── jobs ────► S3 state bucket ──► Databricks (sync + pipelines)
 NSE, IBJA, Yahoo, Massive               │       ▲                 │
 Claude Code (subscription) ◄────────────┘       │                 ▼
 Telegram ◄────────────── trader/telegram.py     │          S3 app bucket ──► Lambda upx-app-web ──► phone
                                                 │
 Lambda upx-responder (every minute) ────────────┤  answers Telegram when no session runs
 Lambda upx-guardian (every 5 min, market hours) ┘  safety net for a dead session
```

- **Why the kicker:** GitHub's scheduled workflows can start hours late. EventBridge fires at the exact IST time
  and the kicker (`lambdas/kicker.py`) starts the workflow; its allow-list holds the 8 workflows it may start.
- **Why GitHub Actions for the jobs:** free minutes, the repo's code at `main`, and secrets per environment. Jobs
  that must answer in seconds (Telegram, the safety net, the app) are Lambdas instead.
- **One code bundle:** the kicker, responder and guardian run this repo's `core/`, `trader/` (without the MCP
  server), `lambdas/` and three `shadows/` files from one zip (`infra/aws/lambdas.tf`), so a Lambda and a workflow never disagree about
  the rules.

## 2. The code: nine layers

Arrows point from a layer to what it imports. `core/` imports nothing of ours. Two exceptions to "downward only" are
listed under the table.

```
 app/ + lambdas/ ──┐   scripts/ ──┐    appdata/ ──────────┐
                   ▼              ▼                       ▼
                 trader/ ◄──── shadows/ + backtest/   pipeline/ + lakehouse/
                   │              │                       │
                   └──────────────┴──────► core/ ◄────────┘
 infra/ + .github/  (Terraform and workflows: run the code, import none of it)
 docs/              (this folder)
```

| Layer | Files | What it holds | Start at |
|---|---|---|---|
| Core shared library `core/` | 10 | Storage (S3 or a local folder), the Upstox client and its rate limiter, HTTP with retries, SSM secrets, the journal, costs, indicators, NSE files | `storage.py`, `upstox.py` |
| AI trading engine `trader/` (+ `prompts/`, `.claude/skills/`) | 16 | MCP server and engine, screen, facts packet, risk gate, ledger, exit rules, swing and long-term pools, ranking, lessons, morning brief, Telegram | `server.py` → `engine.py` → `risk.py` |
| Shadow strategies and backtest `shadows/`, `backtest/` | 14 | Rule strategies parsed from `docs/STRATEGIES.md`, their simulator and ledgers, families and luck lines, the minute backfill and the backtest | `rules.py`, `run.py` |
| Lakehouse `pipeline/`, `lakehouse/` | 13 | Bronze, silver and gold pipelines for trading, shadows and market data; the sync that copies the state bucket and starts them | `lakehouse/sync.py` |
| App data and queries `appdata/` | 33 | The app's nightly and live files, markets, stock list, forecasts, the Databricks dashboard, the stories, 23 SQL queries | `export.py`, `live.py` |
| Phone app and Lambdas `app/`, `lambdas/` | 8 | The one-file app; the kicker, app server, Telegram responder and guardian | `app/index.html`, `kicker.py` |
| Operations scripts `scripts/` | 7 | Isolation check, once-a-day claim, token expiry check, transcripts, replay, rehearsal report | `check_isolation.py` |
| Infrastructure and CI `infra/`, `.github/` | 27 | Terraform for AWS (buckets, Lambdas, schedules, OIDC bootstrap, secure bucket module) and Databricks; 12 workflows | `infra/aws/kicker.tf`, `terraform.yml` |
| Documentation | 13 pages | Goal, plan, this page and the others | `README.md` |

Exceptions: the engine uses the shadows' setup scan (`shadows/intraday.py`), so live signals and shadows share one code; and
the brief uses `appdata/markets.py`. The Lambdas ship without `appdata/`, so the engine loads the brief only inside a
session (`tests/test_ops_lambdas.py` checks that the Lambdas still start).

## 3. Jobs: inputs and outputs

| Workflow | Module | Reads | Writes |
|---|---|---|---|
| `trading-session.yml` | Claude + `trader/server.py` (MCP) | Upstox candles, quotes, news; `state/` | `journal/`, `state/`, `feed/`, `transcripts/`, Telegram |
| `pools.yml` | `trader/pools.py` | Upstox daily candles, ratios, news; `state/` | `journal/<day>-<pool>`, `state/<pool>.json`, Telegram |
| `shadows.yml` | `shadows/run.py`, `shadows/daily.py` | Upstox 1-minute and daily candles, NSE files | `shadows/` |
| `nse.yml` | `core/nse.py` (evening), `trader/brief.py` (brief) | NSE, Upstox, Yahoo, Massive, IBJA | `nse/`, `brief/`, Telegram |
| `lakehouse.yml` | `lakehouse/sync.py`, `appdata/forecast.py`, `appdata/export.py` | state bucket, gold tables | landing volume, pipelines, `gold.forecasts`, `app/data/desk.json` |
| `live.yml` | `appdata/live.py` | Upstox quotes, today's journal | `app/data/live.json` |
| `stories.yml` | `appdata/stories.py` | app data, the brief | `app/data/stories.json` |
| `lessons.yml` | `trader/lessons.py` | 14 days of each pool's journal | `lessons/`, Telegram |
| `backfill.yml` | `backtest/backfill.py` | Upstox 1-minute history | `history/` |
| `backtest.yml` | `backtest/run.py` | `history/`, `shadows/intraday/` | `backtest/` |
| `terraform.yml` | Terraform | `infra/` | AWS and Databricks |
| `ci.yml` | tests, isolation check | the repo | – |

## 4. Design rules the code follows

- **Money rules in code, not in prompts:** the risk gate (`trader/risk.py`) checks every order; the prompt only
  explains them.
- **One store interface:** every job reads and writes through `core/storage.py`, which is how rehearsals redirect
  every write to `rehearsal/` with one switch.
- **Journal everything:** every decision is saved with its facts, so a day can be replayed offline.
- **One rate limiter for Upstox** (`core/upstox.py`): 50/s, 500/min, 2,000 per 30 minutes; planned use stays under
  10% in market hours.
- **The app and the dashboard read the same queries** (`appdata/queries/`), so they cannot disagree.
- **Kept apart:** the AI never reads the forecasts or the backtest, and takes only the exit choice from the shadows; shadows never touch a real ledger.

## 5. Keeping the map current

The understand-anything map lives in `.ua/` (not committed). Rebuild it with `/understand` (incremental after the
first run) and `/understand-dashboard` to explore it; update this page at each review.

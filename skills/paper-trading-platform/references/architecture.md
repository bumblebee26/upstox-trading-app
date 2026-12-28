# Architecture and setup

Worked example: [ARCHITECTURE.md](https://github.com/bumblebee26/upstox-trading-app/blob/main/docs/ARCHITECTURE.md),
[SETUP.md](https://github.com/bumblebee26/upstox-trading-app/blob/main/docs/SETUP.md) and
[DATA_MODEL.md](https://github.com/bumblebee26/upstox-trading-app/blob/main/docs/DATA_MODEL.md).

## The parts and why each is there

| Part | Example uses | Why |
|---|---|---|
| Start jobs on time | EventBridge Scheduler and a small "kicker" Lambda | GitHub's own schedules can start hours late |
| Run jobs | GitHub Actions | Free minutes for a public repo; runs the reviewed code on `main` |
| Answer within seconds | Lambdas: chat bot, safety net, app pages | A workflow takes too long to start |
| Keep state | A private, versioned S3 bucket | Versioning is the undo when a job writes something wrong |
| AI trader | Claude Code with the trader's own MCP tools only | It can do nothing the tools don't offer |
| Analytics | Databricks: bronze, silver, gold tables | Joins each signal to its decision and result |
| Talk to the user | A Telegram bot | Approvals, alerts and a stop button on a phone |
| Show results | A one-file web app | Reads prepared files, so it needs no database |

Free plans have limits that change; check the current ones before promising a cost. A laptop with a local folder can
replace all of this for a first version.

## Code layout

Keep imports pointing one way, so rules are written once:

- `core/`: storage, market data, costs, indicators, journal. Imports nothing else of yours.
- `trader/`: risk gate, ledger, engine, exits, AI tools.
- `shadows/` and `backtest/`: use the live entry, cost and exit code. A second copy will drift.
- `lambdas/`, `app/`, `infra/`: thin edges.

Files worth reading first:
[risk.py](https://github.com/bumblebee26/upstox-trading-app/blob/main/trader/risk.py) (the gate),
[engine.py](https://github.com/bumblebee26/upstox-trading-app/blob/main/trader/engine.py) (the trading day),
[server.py](https://github.com/bumblebee26/upstox-trading-app/blob/main/trader/server.py) (the AI's tools),
[storage.py](https://github.com/bumblebee26/upstox-trading-app/blob/main/core/storage.py) (one door for reads and writes),
[kicker.tf](https://github.com/bumblebee26/upstox-trading-app/blob/main/infra/aws/kicker.tf) (the schedules).

## Design choices worth copying

- **One storage interface.** One switch then sends every write to a `rehearsal/` folder, for a full practice day.
- **One rate limiter** for the data API, shared by every call in a job.
- **Times carry their time zone** everywhere. Mixed zones caused crashes and wrong times in reports.
- **Journal every decision with the facts it was made on**, including trades not taken.
- **Big files load on demand.** Phones cap what a page can save, so watch the size of the app's main data file.

## Setting it up

1. Create accounts, then a one-time bootstrap from the user's own computer: the infrastructure state store and the
   roles the repo signs in with. The repo's automation must not be able to change these.
2. Prefer short-lived sign-in from the repo to the cloud. Where a long-lived key is unavoidable, limit it to the
   exact folders its job writes.
3. The user adds the secrets: market-data token (read-only), bot token and chat ID, AI token.
4. Protect `main`: changes arrive through pull requests with passing tests, and infrastructure changes wait for the
   user's approval.
5. If older projects share the account, give every resource a common prefix and add a check that fails when code names
   another project's resource.

Test each scheduled function with only the files it ships with; a missing import otherwise shows up in market hours.

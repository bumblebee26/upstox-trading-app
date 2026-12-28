# upstox-trading-app

A paper-trading platform for NSE stocks: dummy money only, no broker link, nothing here is investment advice.

It learns, with three paper pools (intraday ₹40,000, swing ₹60,000, long-term ₹1,00,000), whether any way of
trading makes money after all costs. An AI trader runs each real pool inside hard limits held in code; dozens of
rule-based shadow strategies and a NIFTYBEES benchmark run beside it for comparison. Prices come from the Upstox
API (read-only Analytics token). Reports and approvals go to Telegram; a phone web app and a Databricks dashboard
show the results.

It replaces the earlier `paper-trader` and `stocks_lakehouse` repos and shares no resources with them.

## Docs

Start with the **Field Guide**: [docs/FIELD_GUIDE.md](docs/FIELD_GUIDE.md), with a visual version in
[docs/field-guide.html](docs/field-guide.html) (download it and open it in a browser).

| Doc | Read it for |
|---|---|
| [GOAL.md](docs/GOAL.md) | What the platform is for and the bar for real money |
| [PLAN.md](docs/PLAN.md) | Where things stand, what comes next, the limits it works within |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | How the code and the cloud fit together; every job's inputs and outputs ([architecture.html](docs/architecture.html)) |
| [TRADING.md](docs/TRADING.md) | The three real pools: who decides, the hard limits, fills, costs |
| [STRATEGIES.md](docs/STRATEGIES.md) | Every shadow strategy and how shadows are judged |
| [DATA_MODEL.md](docs/DATA_MODEL.md) | Where every piece of data lives: state bucket, lakehouse tables, app files, secrets |
| [APP.md](docs/APP.md) | The phone app, its data and the stories |
| [TELEGRAM.md](docs/TELEGRAM.md) | Every bot command, button and message |
| [OPERATIONS.md](docs/OPERATIONS.md) | The daily schedule, what the owner does, alerts, go-live, reviews |
| [SETUP.md](docs/SETUP.md) | Building it from nothing: bootstrap, GitHub environments, secrets |
| [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Problems already met, their cause and the fix |
| [DECISIONS.md](docs/DECISIONS.md) | Every owner decision, its date and where the code applies it |
| [CLAUDE.md](CLAUDE.md) | Working rules for Claude |

## The skill

[skills/paper-trading-platform](skills/paper-trading-platform/SKILL.md) teaches Claude to build and run a platform like
this one: dummy money only, not investment advice. Install it in Claude Code:

```
claude plugin marketplace add bumblebee26/upstox-trading-app
claude plugin install paper-trading-platform@upstox-trading-app
```

## Checks

- Tests: `python -m unittest discover -s tests -t .`
- Isolation from the old repos: `python scripts/check_isolation.py`

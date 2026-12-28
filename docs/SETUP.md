# Setup

*How the platform is put together from nothing, and where each setting and secret lives. As of 25 Dec 2026.
Dummy money only. Secrets are added by the owner; never paste a token into chat, code or a commit.*

## What you need

- AWS account (free plan; region `ap-southeast-2`), used only for S3, Lambda, EventBridge Scheduler, SSM, IAM and
  CloudWatch Logs.
- Databricks Free Edition workspace with Unity Catalog (catalog `upx`).
- GitHub: this public repository (free Actions minutes, rulesets).
- Upstox: a read-only **Analytics** token. No trading token, no broker link.
- Telegram: a bot (its name and description say "paper trading") and the owner's chat ID.
- Claude: the owner's subscription token for Claude Code (`claude setup-token`).
- Terraform 1.10 or newer on the owner's PC (for the bootstrap only).

## 1. Bootstrap (once, from the owner's PC)

`infra/bootstrap` creates what CI must never be able to change: the Terraform state bucket and the roles GitHub
signs in with.

```
cd infra/bootstrap
terraform init
terraform apply
```

It makes:
- the state bucket for this repo's Terraform state (protected from deletion);
- the GitHub OpenID Connect provider and two roles: `upx-gha-plan` (read-only, for pull requests) and
  `upx-gha-apply` (makes changes, only from the `infra` environment);
- `upx-boundary`, the most any `upx-` role or user may ever do.

Its own state stays on the PC (not committed).

## 2. GitHub settings (the owner makes these)

**Environment `infra`** (required reviewer: the owner). Used only by `terraform.yml` to apply.
- Variable `DATABRICKS_HOST`; secret `DATABRICKS_TOKEN` (the Databricks apply is skipped until they exist).

**Environment `trading`.** Used by every job that runs the platform.
- Secrets `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`: the `upx-gha-trader` IAM user's key (created by
  `infra/aws/main.tf`; make the key in the AWS console).
- Secret `CLAUDE_CODE_OAUTH_TOKEN`: the subscription token (trading session, pools, stories).
- Variable `DATABRICKS_HOST`, secret `DATABRICKS_TOKEN`: the lakehouse, the 20:05 forecasts.
- Variable `DATABRICKS_TOKEN_EXPIRES`: that token's expiry date, like `2027-02-24` (or `never`), for the Telegram warning.
  Change it whenever you renew the token.

**Rulesets:** `main` takes changes only through pull requests with passing checks (Python tests, the isolation
check, Terraform fmt, validate and plan, Checkov, CodeQL).

## 3. Secrets in SSM (`/upx/`)

Add in the AWS console (SecureString): `/upx/upstox-analytics-token`, `/upx/telegram-bot-token`,
`/upx/telegram-chat-id`, `/upx/github-dispatch-token` (a fine-grained GitHub token that may only start this repo's
workflows; the kicker uses it), `/upx/massive-api-key` (US prices). Jobs read them through `core/ssm.py`.

## 4. AWS and Databricks (from CI)

Merge to `main` → `terraform.yml` plans `infra/aws` and `infra/databricks`, then waits for the owner's Approve in
`infra`, then applies:

- `infra/aws`: the state and app buckets (`infra/modules/secure_bucket`: private, encrypted, versioned,
  HTTPS-only), the trader IAM user, the app pages and the `app_web` Lambda with its public URL, the kicker Lambda
  and its 17 schedules, the responder and guardian Lambdas.
- `infra/databricks`: schemas bronze, silver and gold; the landing and history volumes; the workspace files; the
  three pipelines; the app dashboard (then published).

## 5. Check it works

1. Actions › CI: all tests and the isolation check pass.
2. The next scheduled brief arrives on Telegram at 08:40; the app shows today's data after 08:50.

## Isolation from the old repos

Every resource is named `upx-` and every SSM parameter sits under `/upx/`. Nothing may read or write a resource
of `paper-trader` or `stocks_lakehouse`; `scripts/check_isolation.py` fails CI if code names one (a line that only
looks like one ends with `# isolation-ok`).

| Resource | Old repos (archived 1 Dec) | This repo |
|---|---|---|
| Name prefix | `stocks-`, `stocks-trader-` | `upx-` |
| Terraform state | `stocks-lakehouse-tfstate-<account>` | `upx-tfstate-<account>` (from `infra/bootstrap`) |
| S3 buckets | landing, trader state, desk app | `upx-state-<account>`, `upx-app-<account>` |
| SSM | `/stocks/*`, `/stocks-trader/*` | `/upx/*` only |
| IAM, Lambdas, schedules, logs | `stocks-*` | `upx-*` |
| Databricks | catalog `stocks` | catalog `upx`, its own volumes, pipelines and dashboard |

History came across once, by copy, on 27 Nov (the `history` volume); nothing reads the old resources.

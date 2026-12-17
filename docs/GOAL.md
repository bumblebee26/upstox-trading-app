# What the platform is for

*Dummy money only. No broker, bank or demat link. Nothing here is investment advice. As of 4 Dec 2026.*

## The goal

**Learn whether any way of trading NSE stocks makes money after all costs, so that any real-money decision rests
on evidence.** Until the evidence says otherwise, the answer is "no go".

Three paper pools test three horizons with an AI trader (intraday ₹40,000, swing ₹60,000, long-term ₹1,00,000).
Rule-based shadow strategies and a NIFTYBEES benchmark run beside them, so the AI is always compared with
something simpler.

## What counts as winning

- **After costs, not before.** Upstox's real charges, half the bid/ask spread and 0.05% slippage are in every
  result. On intraday trades costs run about 0.25–0.3R a trade, so a setup must be good, not just right.
- **Better than luck.** With many strategies running side by side, one will look good by chance. A strategy counts
  only above the luck line of its family (`docs/STRATEGIES.md` §7).
- **Better than the simple choice.** Swing and long-term must beat holding NIFTYBEES over the same days; intraday
  must beat the best rule-based shadow after the cost gate (about −0.09R a trade in the 2022–26 backtest).

## The bar for real money

Carried from the old system (written 23 Nov 2026); the owner reconfirms it at the review on the weekend of 26–27 Dec. All must hold:

1. At least 200 intraday trades with a positive net after all costs.
2. Profit factor at least 1.2, and the lower 95% bound of the average R above 0.
3. The largest fall under 8R.
4. The latest walk-forward backtest of the live rules at 0R or better.
5. No reconciliation mismatch in the last 10 trading days.

## What it must avoid

- Trading to fill a day: a day with no trade is fine; a forced trade costs fees and teaches little.
- Widening a stop to get past a limit (code refuses it).
- Invented news or numbers: every reason uses numbers from the tools.
- Untested outside ideas going straight into the rules: an idea becomes a paper shadow first, and code limits
  change only at reviews (`docs/DECISIONS.md`).

## Where the AI is told this

- The intraday session: `prompts/session.md` and `.claude/skills/intraday-playbook/SKILL.md`.
- Swing and long-term: the candidates and plan prompt in `trader/pools.py` (no council from 14 Dec).
- The limits it cannot cross: `trader/risk.py`, described in `docs/TRADING.md`.

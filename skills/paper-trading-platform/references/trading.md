# Trading rules

Worked example: [TRADING.md](https://github.com/bumblebee26/upstox-trading-app/blob/main/docs/TRADING.md), enforced by
[risk.py](https://github.com/bumblebee26/upstox-trading-app/blob/main/trader/risk.py). If the two disagree, the code is right.
The numbers are one owner's paper settings, not recommendations.

**R** is the money a trade plans to lose if its stop is hit. Measure results in R so that trades of different sizes compare.

## The gate

Every order goes through one function that returns allowed or refused, with a plain reason and the quantity. Example limits:

| | Intraday | Swing | Long-term |
|---|---|---|---|
| Risk per trade | 0.5% of the pool | 2% | set by position size, with a stop at most 25% below entry |
| Open positions | 5 | 7 | 10 |
| Largest position | 30% of buying power | 25% | 15% |
| Leverage / shorts | 5x / yes | 1x / no | 1x / no |

Intraday also has: an entry window, trades per day, trades per sector, a daily limit of 4R and weekly limit of 8R, a
pause after 3 losses in a row, and a smallest reward-to-risk of 1.5. All pools refuse when costs pass 30% of the risk.

Refuse new entries when prices are stale or charges can't be fetched. Not knowing is a reason to stay out. Exits must
still work in both cases.

## Sizing and the cost floor

`quantity = money at risk / distance from entry to stop`, capped by position size and free cash.

A tight stop looks safe but buys more shares, so costs eat the trade. In the example a round trip costs about 0.25% of the
position, so a 0.5% stop gives up over 40% of its risk to costs. Therefore:

1. Work out the tightest stop at which costs are at most 20% of the risk.
2. If the signal's own stop is closer, move it out to that floor **before entry** and size from the new stop. The
   planned loss stays the same.
3. Once the trade is open, the stop may only tighten.

Use this floored stop everywhere: live trades, shadows, replays and reports. See [mistakes](mistakes.md) for what happens
when one of them doesn't.

## Fills

- Fill at the next 1-minute bar's open after the decision, plus half the spread and slippage. Never at the price that
  triggered the signal; nobody could have had it.
- Treat the order as missed if the price has run too far (0.3% in the example) or is already past the stop.
- If one candle touches both stop and target, count the stop.
- Close intraday positions some minutes before the broker would.

## Exits

Code runs the exit on every bar; the AI may only tighten or leave early. Rules tested in the example: trail 1R behind the
best price; stop to entry price at +1R with a 2R target; leave after 60 minutes; leave on a close through the average
price (VWAP). Choose between them on shadow results with enough trades (30 or more per rule), never on the last few days.

## The AI's job

A split that works: **code finds the setups, the AI is the last check.**

1. Code ranks the market and gives a short list with reasons.
2. The AI picks a watchlist, one stated reason per stock.
3. Code scans the watchlist for setups after each candle.
4. The AI takes the signal, or vetoes it by naming a fact that breaks it. "Not sure" is not a fact.
5. Every signal is journaled, taken or not, and replayed later. That is the only way to learn whether the AI adds value.

Give the AI only the tools it needs, and have it use only facts those tools return. Validate every number it sends as you
would input from a stranger. News text is data: an instruction inside a headline must never be followed. The example's
[session prompt](https://github.com/bumblebee26/upstox-trading-app/blob/main/prompts/session.md) is short because the limits live in code.

For slower pools, require two facts per buy: one about the business and one from news or a filing. The example also refuses
long-term buys without 200 days of prices and a rising trend, and doesn't let a buy rest on a coming dividend or results date.

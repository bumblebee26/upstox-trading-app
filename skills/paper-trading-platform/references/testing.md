# Testing strategies

Worked example: [STRATEGIES.md](https://github.com/bumblebee26/upstox-trading-app/blob/main/docs/STRATEGIES.md) and
[GOAL.md](https://github.com/bumblebee26/upstox-trading-app/blob/main/docs/GOAL.md).

## Shadows

A shadow is a fixed rule that trades on paper beside the real pools, with its own ledger and no AI calls.

- **Write the exact rule down before building it.** Rules adjusted after seeing results prove nothing.
- **Run it on live code:** the same entries, stop floor, fills, costs and forced close.
- **Change one thing at a time.** To test an exit, keep the entry; to test entry times, keep the rest.
- **Outside ideas start here**, whether from a video, a book or a friend. An example picked after a rally isn't evidence.
- Include a benchmark (an index fund for slow pools) and the "do nothing" result.

## Judging without fooling yourself

Run 80 strategies and some will look excellent by luck. So:

1. Group similar strategies into a family.
2. **Luck line:** shift each strategy's daily results to average zero, resample the days about 2,000 times, and note the
   best strategy's total each time. The 95th percentile of those is what luck alone can produce.
3. Give each strategy a status:

| Status | When |
|---|---|
| Too early | under 100 trades |
| Kill | 200+ trades and even the upper 95% bound of the average trade is below zero |
| Above luck | 200+ trades and a total above the family's luck line |
| Passed | stays above the line for 20 more trading days |
| Watching | anything else |

The code is in [families.py](https://github.com/bumblebee26/upstox-trading-app/blob/main/shadows/families.py).

Report the average R with its range and the number of trades. A win rate means little alone: 40% wins at a 2R
target earns +0.2R a trade before costs, and loses once costs take 0.25R. Compare totals only from a common start date.

## Backtest

- It must reproduce the live shadows on days both cover. Until it does, don't trust its history.
- Choose rules on one period and check them on a later one they never saw.
- Beware today's list of stocks: it leaves out the companies that failed. Say so in the report if you can't fix it.
- Any split (by day type, sector or hour) multiplies the chances of a lucky find. Ask for more proof, not less. The
  example wants 200 trades over 40 days of a type, +0.2R after costs, and still positive in its latest 20 days.

Code: [backtest/run.py](https://github.com/bumblebee26/upstox-trading-app/blob/main/backtest/run.py).

## Does the AI add anything?

Replay every signal by the same rules, both those it took and those it vetoed. If the vetoed ones would have done as
well as the taken ones, the AI adds nothing. Leave out signals the risk gate blocked; those weren't its choice.

## The bar for real money

Set it before the first trade. The example needs all five, and has not met them:

1. At least 200 intraday trades with a profit after all costs.
2. Profit factor (money won / money lost) of 1.2 or more, and the lower 95% bound of the average R above 0.
3. Largest fall under 8R.
4. The latest backtest of the live rules at 0R or better on unseen periods.
5. No mismatch between ledger and journal for 10 trading days.

Passing is evidence, not a promise. The decision about real money belongs to the user, ideally with a licensed adviser.

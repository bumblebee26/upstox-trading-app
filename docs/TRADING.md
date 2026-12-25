# Trading: the three real paper pools

*Dummy money only; never investment advice. As of 4 Dec 2026. The limits below are read from `trader/risk.py`
(`POOLS`); if this page and the code disagree, the code is right and this page is out of date.*

**The AI decides; code guards the money.** Claude chooses what to buy, sell, hold, add, trim or exit, and sets the
stop and target. Code sizes every trade, checks every limit, fills the order, fires the stop and keeps the ledger.
Code limits change only at reviews (`docs/DECISIONS.md`). The AI may tighten, trail or exit a stop; it may never
widen one (`RuleBroken` in `trader/risk.py`).

## 1. The pools

| | Intraday | Swing | Long-term |
|---|---|---|---|
| Capital | ₹40,000 | ₹60,000 | ₹1,00,000 |
| Objective | highest net P&L for the day after costs, flat by 15:15 | highest profit per position over its hold | highest profit per position over its hold |
| Who decides | Claude in the trading session (MCP tools) | Claude (Opus) alone, from candidates picked on fundamentals and news (from 14 Dec) | same as swing |
| When it decides | the list after the pre-open auction (09:13), then each 5-minute candle to 15:15 | every trading day at 20:45, after the lakehouse load | Saturdays at 10:15, and on weekdays when a holding has results or news |
| Risk per trade | 0.5% of the pool (from 14 Dec) | 2% | none set; a −25% floor if the AI's stop is not tighter |
| Most open at once | 5 | 7 | 10 |
| Largest position | 30% of buying power | 25% | 15% |
| Leverage, shorts | 5×, yes | 1×, no | 1×, no |
| Entry window | 09:30–14:30 | – | – |
| Trades a day | at most 10; at most 2 per sector, 1 open per sector | – | – |
| Loss limits | 4R a day, 8R a week (then sizes halve), a 30-minute cool-off after 3 losses | – | – |
| Reward to risk | at least 1.5 | – | – |
| Stop checked | every minute by code, with the setup's exit rule | at each close | at each close |

All pools: share price at least ₹50; costs at most 30% of the trade's risk; 0.05% slippage. Quantity comes from
the AI's own stop, so every trade risks the same rupees. A refusal by the gate is final; the AI may not retry
with a different stop just to get past a limit.

## 2. One intraday trade

**From Mon 14 Dec (owner, 12 Dec): the list, code's signals and the shadows' exits.**
1. **List.** `build_list` waits for NSE's pre-open auction to finish (order entry closes at random between 09:08
   and 09:10; matching ends 09:12), then ranks every NSE stock by the gap, pre-open volume and overnight news.
   Rebuilt after the 09:30 candle, at 10:30 and at 12:30, adding relative volume, the move from the open, the
   side of VWAP (Upstox's average price) and strength against the sector index. Loss-making companies (P/E at or
   below 0) are dropped. Up to 20 rows with code's reasons (`trader/screen.py`, `Engine.build_list`).
2. **Watchlist.** Claude picks from the list with `set_watchlist`, one reason a stock (news, filings, the open).
3. **Signals.** After each 5-minute close `scan_setups` runs the shadows' four core entries on the watchlist's
   finished bar, with the same code: E02 opening range breakout (15 minutes), E04 VWAP reclaim or loss, E05
   previous day high or low break, E09 first pullback. One trade per stock a day.
4. **Take or veto.** `take_signal` goes through the risk gate (sized from the signal's stop at 0.5% risk, costs
   priced on a 2R exit) and fills like any trade. A signal stop closer than the cost floor (the tightest stop with
   costs at most 20% of the risk, `risk.min_stop_pct`) is moved out to it first, so the loss is still 0.5% but the
   trade isn't refused for costs (owner, 14 Dec: 73 of 74 signals were refused that day). Journaled as `stop_floor`. `veto_signal` needs a named fact. Each signal is journaled as a
   review, so a vetoed one is replayed at 16:10 and shows in the review log.
5. **Exit.** Code runs the setup's exit rule every minute (`trader/exits.py`, the same as the shadows'): X3
   trailing stop, X4 breakeven at +1R then target 2R, X5 out after 60 minutes, X7 out on a 5-minute close through
   VWAP. Each Friday the shadow job picks, per setup, the rule with the best average R over about 40 shadow days
   among those with 30+ trades (X4 until then) and writes `shadows/exit_choice.json`. Only shadow days from 28 Dec
   count, when the core setups' shadows started using the same cost floor as live trades (24 Dec review: X5 had
   been chosen on the setups' narrow stops; live, it reached 1 target in 27 trades). Claude may tighten a stop
   or exit early; never widen.

The steps below describe the council flow used until 11 Dec; `review_trade` and `place_trade` remain for replays.

1. **Screen.** `screen` once per 5-minute candle; the AI picks at most three names (`trader/screen.py`).
2. **Facts.** `get_facts` builds a packet: candles at 1, 5 and 15 minutes and daily, every indicator and pattern
   in the catalog, levels, volume, sector and index, news and filings, flows, costs, and the pool's own record
   (`trader/facts.py`).
3. **Review.** `review_trade` with the setup's name (one of the playbook's 12, `engine.SETUPS`; anything else is
   refused, so results and the base rate group by setup), entry, stop, target and reasons. The risk gate checks every limit and the costs,
   including half the bid/ask spread seen now. The quick council then scores it: a skeptic and a tape reader
   (Claude Sonnet, who see only the facts, never the AI's reasons) give their chance that the target is hit
   before the stop or 15:15; a base rate worked out by code (how often the setup reached its target here)
   counts once the setup has 10 real trades (`trader/council.py`). The review also returns the trade's own bar:
   `break_even_pct` = (1 + costs ÷ risk) ÷ (1 + reward:risk, counted at most 2.5) and `take_from_pct`, 5 points
   above it. The playbook says to take the trade when the council reaches `take_from_pct`, not 50%, unless a
   member names a fact that breaks the setup. The AI makes the call; every score is logged.
   At 16:10 the shadow job replays each reviewed-but-skipped trade with its own stop and target and reports
   what it would have done, so the council's percentages can be checked against outcomes.
   It also writes them to the journal (`skip_outcome`) and its run log; `gold.review_log` joins every review with
   its decision and result, shown on the Scorecard as "Reviewed trades". From 28 Dec (review 2) a skipped signal
   is replayed on the stop the live trade would have had (the cost floor) and its `r` is after Upstox's charges,
   sized like a live trade (₹200 risk); `r_before_costs` keeps the old measure.
   Trades the AI took are replayed the same way (`taken_outcome`), beside their real result (`real_r`), so January's
   review can compare its choices with its vetoes; a signal the risk gate blocked says so (`blocked`),
   and so does a veto that only names a gate limit (`gate_veto`); neither is the AI's judgement of the trade.
   **Stops and costs (10 Dec):** costs are about 0.25% of the position for a round trip, and risk is fixed, so a
   tight stop buys more shares and loses a large share of the risk to costs (a 0.5% stop: about 43%, needing ~57%
   wins). The playbook asks for stops at real levels, targets of 2R or more reachable today, and costs at most
   20% of the risk; `get_facts` gives `costs.min_stop_pct`, the tightest stop that meets it (the gate's hard limit
   stays 30%).
4. **Approval.** In auto mode (the default) the trade goes ahead. With `/auto off`, Telegram asks YES/NO and no
   answer within 3 minutes means no trade.
5. **Fill.** `place_trade` fills at the next 1-minute bar's open after the decision, never at the price that
   triggered it, plus half the spread and 0.05% slippage. If Upstox hasn't published that bar yet, the engine
   looks again after it ends, then falls back to the live quote. The order is missed if that open is more than
   0.3% from the planned entry or past the stop. The decision's time and price are saved beside the fill.
6. **Manage.** `adjust_stop` may only tighten or trail; `exit_position` closes at the live price. Code fires stops on
   the latest finished 1-minute candle.
7. **Close.** Code squares off everything at 15:15. `end_of_day_report` writes the day's summary.

Every step is written to the journal with its facts, so any day can be replayed (`scripts/replay.py`).
The session runs in two phases, 08:58–12:25 and 12:27–15:20, so neither run hits GitHub's job limit.

## 3. Swing and long-term (`trader/pools.py`)

Each run, weekdays at 20:45 (after the 20:05 lakehouse load; owner, 13 Dec) and Saturdays at 10:15 for long-term:

1. Fill yesterday's decisions at today's open (same costs as above).
2. Fire stops on today's close.
3. On a decision day, read the lakehouse inputs the 20:05 export saved (`brief/pools.json`: `gold.watchlist`, the
   deals board, 10 days of NSE filings, board meetings in the next 3 weeks; Nifty 500 only). If today's file is
   not there yet, wait up to 30 minutes, then use the last one and say so in the report.
4. Candidates (up to 10):
   - **Swing:** the gold watchlist's stocks in an uptrend or at a 52-week high (not at a low), best score first,
     without loss-makers (P/E at or below 0) or heavy borrowers (total liabilities at least 2x equity; Upstox's
     balance sheet has no borrowings line, so this is the nearest measure; Financial Services exempt).
   - **Long-term:** quality at a fair price from Upstox's key ratios (`trader/rank.py`).
   - Each carries its Upstox news (3 days), filings, big deals and next results date, plus 400 days of prices.
   - Each candidate's price is Upstox's at 20:45 (from 18 Dec), the same source as its daily prices and the risk
     gate. When the watchlist's close differs by more than 1%, the report says so (⚠️ with both prices).
5. Claude (Opus) writes the plan alone (the council was removed on 13 Dec): buys with stop, target, a fundamental
   fact and a news, filing or deal fact; sells; stop moves.
6. Code refuses a buy without both facts, or for a stock with no news, filing or deal on record, then checks the
   risk limits and queues the orders for tomorrow's open. Each holding keeps its two facts (shown in the app).
7. Long-term only (review 2, from 28 Dec; VAML and IRCTC were bought on a coming buyback and dividend, VAML with
   no 200-day history while falling):
   - **Trend check (code, hard):** a buy needs 200 days of prices, and the price above its 200-day average or the
     50-day average above the 200-day one. Otherwise it is refused (the candidate's `trend_200d` says why, so the
     AI sees it first). It applies to new buys; holdings keep their stops.
   - **Events (the AI's rule, flagged by code):** a buy may not rest on a near-term event (buyback, dividend,
     results, board meeting). The news fact must be about the business, or the fundamental fact must carry the buy
     alone. A news fact naming such an event is flagged ⚠️ in the report.

A hand-started Pools run with "decide now" ticked makes a pool decide on any trading day.

## 3a. Lessons every two weeks (from 26 Dec)

`trader/lessons.py` (Saturdays at 11:30, every 14 days) gives Claude (Opus) the last 14 days of each real pool:
closed trades with their result in R, and for intraday the vetoed and skipped signals with what they would have
done. It writes up to 5 lessons a pool, saved in `lessons/<pool>.json` and sent on Telegram:
- each names its condition, what to do and the trades behind it; fewer than 5 trades is not kept;
- it lasts 6 weeks unless the next run finds it again;
- intraday signals list the lessons for their setup, and a veto may cite one by id; swing and long-term plans see
  them, and a buy that matches one must say how it differs;
- a lesson cited in 3 or more vetoes whose trades would have made money overall is dropped;
- lessons never change code limits, stops or sizes; the owner can drop one with `/drop`.

## 4. Costs

- The live pools take the costs from Upstox's own charges service for every order (`core/costs.py`, `order`).
- Replays and backtests use an offline formula matched to Upstox's replies of 2 Dec 2026: brokerage ₹20 or 0.06%
  (the lower) intraday and ₹20 delivery, STT, exchange 0.00307%, SEBI, stamp duty, GST; DP ₹20 + GST on a
  delivery sell (`intraday_estimate`).
- Costs run about 0.25–0.3R a trade on intraday setups, so a strategy needs a win rate of roughly 43–50% at 1.5R
  just to break even.

## 5. What the AI never sees

- The price forecasts (`appdata/forecast.py`): they are for comparison only; a test fails if any file under
  `trader/` or `shadows/` mentions them.
- The shadows' results and the backtest.
- The morning brief and watchlist go to the agents only from the review on Thursday 24 Dec (first used on Monday 28 Dec; 25 Dec is a market holiday).

## 5a. NSE market hours (from 7 Dec 2026)

Continuous trading runs 09:15–15:30 for every stock. For stocks with derivatives, a closing auction then runs
15:30–15:40 and sets the official close by 15:45 (SEBI circular of 15 Oct 2026; from 3 Aug to 4 Dec the auction was
15:15–15:35 and continuous trading in those stocks stopped at 15:15). Upstox squares off intraday positions at 15:20
from 7 Dec, so the pool squares off at **15:15** (was 15:10), keeping the same 5-minute margin; the guardian closes
what a dead session left from 15:17 and watches until 15:25. Shadows also close at 15:15; in the Aug–Dec history,
where F&O stocks stopped trading at 15:15, they close at the last minute's close instead. The live app file runs
until 15:55 so it picks up the auction close.

## 6. Live paper trading and rehearsals

From Mon 7 Dec every session and pool trades **live on paper**: the real AI, live prices, dummy money, every
message to Telegram (commands in `docs/TELEGRAM.md`). Auto mode is on by default (`/auto off` makes each trade wait
for your YES). From 2 to 4 Dec they ran as **rehearsals**; setting `UPX_REHEARSAL` on a workflow runs one again,
with every write under `rehearsal/` and Telegram kept in a log. See `docs/OPERATIONS.md`.

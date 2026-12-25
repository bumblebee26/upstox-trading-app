---
name: intraday-playbook
description: How the paper trader's AI trades NSE intraday (dummy money) - the opening list, the watchlist, taking or vetoing code's setup signals, exit rules, candle and chart reading, volume and news. Use in the trading session and when reviewing why the AI took or skipped a trade.
---

# Intraday playbook (paper trading, dummy money; never investment advice)

## Objective
The highest **net** P&L for the day after Upstox charges and slippage, flat by 15:15. A day with no trade is
fine; a forced trade is not. Protect the day first: one good trade beats five average ones.

## How the day works (from Mon 14 Dec)
Code finds the setups and runs the exits; you choose the stocks and are the last check on each signal.
1. **The list.** `build_list` waits for NSE's pre-open auction (order entry closes at random between 09:08 and
   09:10, matching ends 09:12) and ranks every NSE stock by the gap, pre-open volume and overnight news; later
   lists add relative volume, the move from the open, the side of VWAP and strength against the sector.
   Loss-making companies are dropped. A row's `notes` say if results are due today and who made a big deal in the
   last session. Rebuild after the 09:30 candle, at 10:30 and at 12:30.
2. **The watchlist.** `set_watchlist` with up to 20 of the list and one line each: why this stock today (the news
   or filing, a gap that held, results, a sector move), and anything in the fundamentals that matters. Read
   `company_news` and `get_facts` for the ones you are unsure of. Fewer, clearer names beat a full list.
3. **The signals.** After every 5-minute close, `scan_setups` runs the four core setups on the watchlist's
   finished bar: opening range breakout (15 minutes), VWAP reclaim or loss, previous day high or low break, first
   pullback in a trend. Each signal has its stop (at the setup's level) and its exit rule.
4. **Take or veto.** Take a signal with `take_signal` unless a **named fact** breaks it: news against it, results
   or a board meeting due today, a level right overhead, the market or sector turning hard against it, a spread or
   circuit problem. The signal's `notes` carry "results due today". A big
   deal in them is context only: never the sole reason to take or veto. Say the fact in `veto_signal`. "Not sure" is not a fact:
   the shadows found these setups, and the replay counts every veto against what the trade would have done.
   **Lessons.** A signal lists the lessons that apply to its setup (learnt every two weeks from this pool's own
   trades, each with its evidence). If the signal matches a lesson's condition, vetoing it is a named fact: write
   the lesson's id, for example "I2: VWAP loss short while Nifty is above its VWAP". Each lesson is scored on what
   the trades it stopped would have made; one that keeps stopping winners is dropped.
5. **Exits.** Code runs the rule the shadows chose for each setup (each Friday, from about two months of shadow
   trades; X4 when no rule has 30 trades yet): X3 trail 1R behind the best price from +1R; X4 stop to breakeven at
   +1R, target 2R; X5 out after 60 minutes unless the target is hit; X7 out on a 5-minute close back through
   VWAP. You may tighten a stop (`adjust_stop`) or leave early (`exit_position`) on clear weakness: a close back
   inside the breakout's range, a big candle against the trade on high volume, news. Never widen a stop.

## What code already does (don't fight it)
- Quantity comes from the stop so every trade risks the same rupees: 0.5% of the pool. A signal's stop closer than
  the cost floor is moved out to it before the gate, so costs stay at most 20% of the risk.
- `end_of_day_report` waits until 15:15 if called earlier; keep cycling anyway.
- The risk gate refuses trades outside its limits (window 09:30-14:30, 5 open, 10 a day, sector caps, 4R daily
  loss limit, cool-off after 3 losses, costs at most 30% of the risk). A refusal is final.
- One trade per stock a day. Stops and exit rules run every minute; 15:15 square-off is automatic.

## Why the stop loss stays (owner's question, 12 Dec)
Skipping a stop because a rise is "expected" breaks the 0.5% sizing and the daily loss limit, and holding losers
while hoping is the most common way traders lose. The shadows test the idea safely instead: X8 counts the stop
only on a 5-minute close (with a hard stop 1.5x away, sized so the loss is still 1R) and X9 leaves early on
weakness. Either goes live only if it passes the pass bar.

## The setups behind the signals
- **Opening range breakout**: a close beyond the first 15 minutes' range with rising volume. Stop inside the range.
- **VWAP reclaim / loss**: a close back over (under) VWAP after a test, volume rising. Stop beyond the test.
- **Previous day high / low break**: the first clean close beyond it. Stop at the bar's low (high).
- **First pullback**: a trend above a rising EMA 20 pulls back to EMA 9 or VWAP and closes strong. Stop at the bar.

Signals carry these names: Opening range breakout · VWAP reclaim · VWAP loss · Previous day high break ·
Previous day low break · First pullback.

## Reading candles and charts
- Reversal candles (hammer, shooting star, engulfing, harami, stars, tweezers) matter only **at a level and after
  a move**. In the middle of a range they are noise.
- Continuation (marubozu, three soldiers or crows, flags, triangles) matters only with the trend and volume.
- Long wicks into a level show rejection; closes show acceptance.

## Volume and the tape
Relative volume is the fuel: breakouts on weak volume fail more often. A buy/sell quantity ratio far from 1 and
a widening spread warn of a thin book. Never chase a candle more than 1 ATR beyond your trigger.

## News reactions
Results, big orders, mergers, management changes, rating changes, regulatory action, pledges. Trade the
**reaction** (price and volume after the news), not the headline. A stock up 8% on results with fading volume
is late; a stock breaking out on results with rising volume is not. Regulatory or pledge news: shorts only, or skip.

## Time of day
09:13 list, 09:15-09:30 watch only (the gate blocks entries). 09:30-11:00 the best breakouts. 11:30-13:30 lunch lull:
fewer, smaller ideas. After 14:30 no new entries; manage and take profits into 15:15.

## Never
Average down; widen a stop; trade on stale data; invent facts not in the packet or news; veto without a fact;
trade to "win back" a loss.

---
name: intraday-playbook
description: How the paper trader's AI trades NSE intraday (dummy money) - objective, cycle, setups, candle and chart reading, volume, news reactions, stops and exits. Use in the trading session and when reviewing why the AI took or skipped a trade.
---

# Intraday playbook (paper trading, dummy money; never investment advice)

## Objective
The highest **net** P&L for the day after Upstox charges and slippage, flat by 15:15. A day with no trade is
fine; a forced trade is not. Protect the day first: one good trade beats five average ones.

## What code already does (don't fight it)
- Quantity comes from your stop so every trade risks the same rupees (1% of the pool, less when India VIX is high).
- The risk gate refuses trades outside its limits (window 09:30-14:30, 5 open, 10 a day, sector caps, 4R daily
  loss limit, cool-off after 3 losses, R:R at least 1.5, costs at most 30% of the risk). A refusal is final.
- Stops are fired by code every minute; you may tighten or trail, never widen. 15:15 square-off is automatic.

## Stops, targets and costs
Costs (Upstox charges, 0.05% slippage each way and half the spread) are about 0.25% of the position for a round
trip. Risk is fixed, so a tight stop buys more shares and the costs eat more of the trade: a 0.5% stop loses
about 43% of the risk to costs and needs a win rate near 57%; a 1.5% stop with a 2R target loses about 19% and
needs about 40%. So:
- Put the stop at a **real level** (below the range, the pullback low, VWAP's test), never just under the last
  candle. `get_facts` gives `costs.min_stop_pct`: the tightest stop that keeps costs at most 20% of the risk.
  If the real level is tighter than that, pass ("costs too high for the room").
- Aim the target at **2R or more**, at a level price can reach today (the day's range, ATR, the next level). A
  setup that only has room for 1.5R is a pass.
- These trades are rarer: strong trends, clean breakouts on high volume, big news reactions. Fewer, bigger moves.

## Each 5-minute cycle
1. `screen` once. Pick at most 3 names worth a look; call `get_facts` on them (more only for a clear reason).
2. A trade needs **three things lined up**: a setup on the 5-minute chart, the 15-minute and daily context not
   against it, and the market (Nifty, sector) not against it. Two of three is a pass, not a trade.
   For every name you read and don't take to `review_trade`, call `note_pass` with the reason in one line.
3. `review_trade` with your honest pros, cons, YES % (your chance the target is hit before the stop or 15:15)
   and the condition that would prove you wrong (`invalid_if`). Set the target at a level price can reach
   today, not far out: a farther target doesn't lower the bar (it counts at most 2.5R).
4. Read the council against the trade's own bar, **not against 50%**. `break_even_pct` is the win rate this trade
   needs to pay off after costs (about 33–52%, from its reward:risk and costs); `take_from_pct` is 5 points
   above it. Take the trade when the council's YES % is at least `take_from_pct`, unless a member names a fact
   that breaks the setup itself (news against it, a level right overhead, the market turning). The skeptic is
   built to find objections, so an objection alone is not a veto: it is already in the council's YES %. If the
   council's YES % is missing (no member answered), skip. Then `place_trade` or `skip_trade` with one line why.
5. Manage open trades from their facts: trail behind structure, exit when `invalid_if` happens, take the gain
   when momentum fades at a level. Then `wait_for_next_candle`.

## Setups (5-minute chart, confirmed by the close, never mid-candle)
- **Opening range breakout** (5/15/30 min): close beyond the range with relative volume ≥ 1.5. Stop inside the range.
- **VWAP reclaim / loss**: close back over (under) VWAP after a test, volume rising. Stop beyond the test's extreme.
- **Previous day high / low break**: the first clean close beyond it; avoid if price already ran 2+ ATR.
- **Gap and go / gap fade**: a gap holding its first 15-minute range (go) or failing it with volume (fade).
- **First pullback in a trend**: price above a rising EMA 20 with ADX > 20, pulls back to EMA 9/20 or VWAP and
  prints a bullish candle (mirror for shorts).
- **Inside bar / NR7 breakout**: compression, then a close beyond it in the trend's direction.
- **Level reactions**: pivots, Camarilla H3/L3 (fade) and H4/L4 (break), value-area high/low and point of
  control, round numbers, 52-week high/low. A level is stronger when several line up.
- **Mean reversion**: RSI(2) under 5 or over 95 at a level, with the daily trend in your favour. Smaller target.

In `review_trade`, `setup` must be exactly one of these names; put the details (levels, volume, strength) in `pros`:
Opening range breakout · VWAP reclaim · VWAP loss · Previous day high break · Previous day low break · Gap and go ·
Gap fade · First pullback · Inside bar breakout · NR7 breakout · Level reaction · Mean reversion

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
09:15-09:30 watch only (the gate blocks entries). 09:30-11:00 the best breakouts. 11:30-13:30 lunch lull:
fewer, smaller ideas. After 14:30 no new entries; manage and take profits into 15:15.

## Never
Average down; widen a stop; trade on stale data; invent facts not in the packet or news; re-propose the same
setup on the same stock within 30 minutes; trade to "win back" a loss.

# The phone app

The approved layout is on the design canvas and in the project doc `claude/APP_LAYOUT.md`. This page says where
the app's pieces live and how its data gets there.

## Opening the app

The app has a secret address. The owner keeps it in Parameter Store at `/upx/app-url` (added by hand, outside
Terraform). It can also be read on the PC:

```
cd infra/aws
terraform init
terraform output -raw app_url
```

Anyone with the link can open the app (it shows paper money only). Only that path is served; any other address
shows "Not found".

## How it works

| Piece | Where | What it does |
|---|---|---|
| The page | `app/index.html` (one file: page, styles, script) | Uploaded to the `upx-app` bucket by Terraform on each apply |
| The server | `lambdas/app_web.py`, `infra/aws/app.tf` | A Lambda function URL serves `/<secret>/<file>` from the bucket |
| The data | `appdata/export.py` | The last step of every Lakehouse start (08:50 IST Monday to Saturday; 13:05, 16:55 and 20:05 IST on weekdays), after the pipelines |
| Datasets | `appdata/queries/*.sql` | One file per dataset; the dashboard (B1c) reads the same files |
| Databricks dashboard | `appdata/dashboard.py` builds `infra/databricks/dashboard.lvdash.json`; Terraform deploys it as "upx paper trader" in Workspace › Shared › upx | The same query files word for word. Pages: Desk, Intraday, Swing, Long-term (each opens on its own pool), Shadows (with "What each shadow does", built from `docs/STRATEGIES.md`), Markets, Feed, Scorecard. After changing a query, run `python -m appdata.dashboard` (a test fails if the file is stale) |
| Live file | `appdata/live.py`, `.github/workflows/live.yml` | Every 10 minutes in market hours (AWS schedule `upx-live`, 09:05-15:55 IST, works 09:15-15:35): Nifty 50, Sensex and India VIX now, the intraday pool's balance and open positions at live prices, today's intraday events, the watchlist and today's Telegram messages, in `data/live.json`. The phone reads it on opening and every 60 seconds while open in market hours; the header then says "Live, 10:45". It never uses Databricks (14 Dec) |

Each export writes:

- `app/data/desk.json`: every other dataset's rows, the market values with their day change, and a list of anything
  that failed. A dataset that fails keeps its previous rows.
- `app/data/forecast_lines.json`, `shadow_trades.json`, `deals.json`: the three biggest lists, loaded when a page
  first needs them (from 26 Dec). With them inside, `desk.json` outgrew the 5 MB a phone can save for when the network
  fails. A Telegram alert says when `desk.json` grows past 4 MB; the job's log line gives its size (`mb`).
- `app/data/stocks.json`: every NSE stock (symbol, name, industry, indices, F&O lot, Upstox link), rebuilt once a
  day. Index lists come from NSE's index files and refresh once a month.
- `history/markets/`: the market values book (today and the previous saved day) and a copy for each day.

## Market values

| Item | Source | Change shown |
|---|---|---|
| Nifty 50, Sensex, India VIX | Upstox quotes | From the previous saved day |
| Gold 999, silver 999 | IBJA (closing PM rate of the latest day) | From the previous saved day |
| USD/INR | Coinbase (live, indicative); MoneyConvert if Coinbase fails | From the previous saved day |
| Mumbai petrol, diesel, CNG | Upstox's Mumbai fuel pages, checked against Goodreturns'; when they differ the app shows Goodreturns' price and a note with Upstox's (from 17 Dec) | From the previous saved day |
| Accenture (NYSE: ACN) | Massive, the last US close (key in `/upx/massive-api-key`) | From the previous saved day |

**World vs India chart (Markets):** five years of daily closes for Nifty 50, Sensex, S&P 500, Nasdaq 100,
Nikkei 225, Hang Seng and FTSE 100, all from Upstox (world indices use Upstox's `GLOBAL_INDEX` keys, served to
the read-only Analytics token). Fetched fresh on every export, so nothing is stored. Each line shows its % change
from the first day in view; the line under the chart compares Nifty 50 with the average of the five world
indices. If every index fails, the last good copy stays.

A first day shows no change. A source that fails keeps its last good value and its date. A scraped price more
than 15% away from the last good one is treated as a misread page and ignored.

## The page

One file, `app/index.html`, with no libraries. Tabs: Stocks (Desk, then a ‹ › switch through Intraday, Swing, Long and Shadows that remembers the last one), Markets, TFeed,
Explore, and Scorecard (your ratings and performance), in the order of the approved layout. The phone remembers the theme, the
tab, every ‹ › switch and the chart choices; it also keeps the last data it loaded, so the app opens offline with
a note saying which copy it shows.

Every chart shows its value range on the left and dates below. Moving a finger or the mouse over a chart (or
tapping it) draws a guide line with a dot on each line, the date on top, and every value at that day under the
chart, highest first.

The app is called Paper Trader. It opens on a green screen with the icon and name for at least 2 seconds,
then fades once the first page is drawn. The green screen shows only when the app is first opened: a reload in the
same tab skips it (the browser remembers until the tab or app is closed).

Pulling down at the top of the page fetches the latest numbers and redraws in place, keeping the tab and the scroll
position; the browser's own pull-to-reload is switched off. The World vs India legend shows each index's flag.

## Stories

A coloured ring round the top-left logo means there is a story you haven't seen; it turns grey once you have
seen them all. Tap the logo to open them full screen: 5 seconds a slide, tap the right side for next and the
left for back, hold to pause, swipe down (or ×) to close. Seen marks are kept on each device.

Claude writes them (`appdata/stories.py`, workflow `stories.yml`, started by the AWS kicker), never in market hours:

| When (IST) | Stories | Model | Kept until |
|---|---|---|---|
| 08:45 weekdays | Morning: the brief, rates and indices that moved, the watchlist (3-5 stories) | Sonnet | midnight |
| 17:10 weekdays | Evening: the day's trades per pool, holdings, the best shadow (2-4 stories) | Sonnet | midnight |
| Saturday 11:00 | Weekly review (last Saturday to Friday) | Sonnet | the next weekly review |
| First Saturday of a month | Monthly review (the month before) | Opus | the next monthly review |
| First Saturday of Jan, Apr, Jul, Oct | Quarterly review (the quarter before) | Opus | the next quarterly review |

Claude gets the day's data and decides what is worth telling (a rate appears only when its move matters). Each
slide has a headline, one or two sentences and a picture the app draws: a big number, bars, before and after,
a short list or the VIX mood. Before saving, a slide is dropped if its shape is wrong, if it quotes a number that
is not in the data, or if it tells the reader what to buy or sell. If Claude fails, plain-data stories are saved
instead. Everything lands in `app/data/stories.json`.

Each intraday trade's details show its own step times (approval, placing, fill, held) once
the evening update has built `gold.trade_timeline`; Scorecard shows the averages of trades taken the current way (from code's
signal; the council's "Gathering facts" and "AI deciding" steps and its trades are left out from 16 Dec), or "No finished trades yet".
"Your calls" says that a vote is open for 24 hours after a trade's message. Scorecard also has
"AI calls: prediction vs actual" (a matrix: trades the AI took or vetoed against whether they made money, from 14 Dec; vetoes by their 16:10 replay, the first per stock and side each day, without those that only name a risk-gate limit; ‹ All › switches to the last day alone; a tap on a box lists its stocks; the last row compares the average results, with a verdict only after 30 trades taken and when the gap is more than twice its margin of error, otherwise "could be luck"; never for one day), "Reviewed trades" (only trades taken: setup, exit rule and the real result), "Lessons in force" (each pool's fortnightly lessons with their evidence) and "Cost of entering late": how far the fill landed from the planned entry, as a share of the risk to the first
stop (`fill_cost_r`, saved with each fill). It is the input for the mid-Dec review's entry-tolerance question.

Removed 15 Dec as repeats: Intraday's Rules compared (the Shadows scoreboard again), the Shadows tab's swing and long-term values card (the scoreboard's Swing and Long-term switch and each pool's own scoreboard), Scorecard's Performance rows (Desk's Each pool) and the Today's read note on the Swing and Long pages (Markets has it). The dashboard's Desk page lost Latest decisions (each pool page has Decisions).

A card whose data does not exist yet stays hidden (no empty boxes), except Time per trade (see above). Where the cards get their data:

| Card | From |
|---|---|
| Market this morning | The latest brief message in the Telegram feed |
| Holiday card (Desk) | Shown only on an NSE holiday, with the next opening day; × hides it for the day. The list comes from Upstox with each export (`holidays` in `desk.json`); the phone checks its own date, so the card needs no job that day |
| Today's read (Markets, and Desk's Market at a glance) | One line worked out from the day's NSE prices (breadth, best and worst sector) |
| Today's list (from 14 Dec) | The live file in market hours: the AI's watchlist with its reason and code's reasons; open positions show their setup and exit rule; a vetoed signal shows its fact |
| P&L: real vs shadows | On each pool page (‹ Real / Shadows / Both ›): Intraday shows Real and the top 9 shadows by net to date; Swing and Long show Real, NIFTYBEES (dashed) and the top 8 by % gain (from 17 Dec; before, the best 5 and worst 2) |
| Intraday rules | One card (from 15 Dec; it was Intraday plan and Auto bar and sizing): the code limits (`trader/risk.py`), auto mode and each setup's exit rule this week (`shadows/exit_choice.json`), read from the trader's state bucket |
| Per-trade candle charts | The export fetches each reviewed stock's 5-minute candles for that day from Upstox |
| Skipped ideas | The same candles: whether the stop or the target came first after the review |
| Holdings now | The pools' saved state, with today's close |
| Suggested | The pool's last decision: its candidates (swing: the gold watchlist's reason, P/E, ROCE) and chosen buys with their fundamental and news facts |
| Review 2: what we learned (Scorecard, top) | `REVIEW` in `app/index.html`: the last owner review's findings and changes, written by hand and replaced at each review. The AI never reads it; its own lessons are the next row |
| Lessons in force (Scorecard) | `lessons/<pool>.json` in the trader's state bucket, read with the pools; expired lessons are not shown |
| TFeed groups | Each message is grouped by how the code starts it: Trades (🟢/🔴 entries, ℹ️ reasons, ✅/❌ closes, 🛑 stop moves, and forecast lines before 14 Dec), Pools (the swing and long-term reports), Reports (☀️, 📒, 🧪, 📚), Briefs (🌅), Alerts (⚠️, 🏖) and Replies (answers to commands). Each chip shows its count; a reply to a trade (stop move, close, forecast) sits indented under it, oldest first. A trade message's "Upstox ↗" (from 18 Dec) opens the stock's Upstox page |
| Stocks to watch (Markets) | gold.watchlist (`pipeline/market/gold.py`), built in the 20:05 run from NSE's daily prices: liquid stocks (₹50 crore+ a day, ₹50+) with volume 2×+ their 20-day average, a 3%+ move or a close at a 52-week high or low, with the trend against their 20, 50 and 200-day averages. Stocks whose official previous close differs from our last close by 2%+ in the past year (a split, bonus or big dividend) are left out. The app shows Nifty 500 members; tap one for its numbers. The 20:05 export saves the top 10 for the 08:40 brief (brief/watchlist.json in the state bucket). Context only, not advice |
| Morning brief (Telegram, 08:40) | `trader/brief.py`: Market (Nifty 50 and Sensex at the last close with its day, India VIX with its level and the code's risk per trade, FII/DII), Overnight (S&P 500, Nasdaq 100, Nikkei 225 with their days; USD/INR; gold 999 from IBJA; the five Indian ADRs' % moves), Today (results due, yesterday's big deals with duplicates counted once and one client's deals joined), Stocks to watch (top 5, each with what today adds) and a one-line Read. Each section can fail on its own. Saved as brief/<day>.json; from 28 Dec the intraday AI gets only the results and big deals of the stocks on its list |
| Time and money | Every date and time is India time (IST, UTC+05:30), and clock times in text say "IST". Data keeps its zone: the journal writes written_at with +05:30 (before 2 Dec it was the runners' UTC; silver converts those), the feed and filings queries return times with +05:30, and the app turns any time with a zone into IST. Money is ₹ unless it says $ (Accenture); Nifty 50 and Sensex are in points and India VIX is an index |
| Telegram in the app | Today's messages come from the state bucket (feed/<day>/): the 08:50 update (`feed_today`) and the 10-minute live file (`feed`), merged with the lakehouse copy by message id, so the morning brief is in the app by 08:50 and TFeed is at most 10 minutes behind in market hours |
| Decisions | On each pool's page, in Today's trades: every row (closed, skipped, passed, not approved, bought, sold) opens on tap to its time, setup, side, quantity, price, entry/stop/target, reward ÷ risk, result, the decision's time and price next to the fill's (decided → filled) and how the fill was priced, and the full why and reason. Desk no longer has a Decisions card |
| Markets charts | One card, ‹ Close to home › then ‹ World vs India ›. Close to home shows one series at a time (Nifty, Sensex, Gold, Silver, USD, ACN buttons) in its own units: Nifty and Sensex from the World vs India history (Upstox); gold, silver, USD/INR and Accenture from five years of Yahoo daily closes (`appdata/markets.py` `close_to_home`, data file `home`), gold and silver turned into ₹ per gram / per kg with that day's USD/INR and lined up with today's IBJA rate. A series that fails keeps its last copy. USD/INR and Accenture tiles show their own day |
| Header dots | Three dots of one size: India VIX (coloured by level: under 15 calm green, 15-20 normal yellow-green, 20-25 nervous amber, over 25 fearful red; the live value in market hours), the mode (Paper money green, Rehearsal amber, Live blue in market hours) and the theme. Tap the VIX or mode dot for its details in its colour; a tap anywhere else closes them. The levels match O1 in `docs/STRATEGIES.md` (a test checks) |
| Rehearsal | Only when `UPX_SHOW_REHEARSAL` is set on the live and lakehouse jobs: the mode dot says "Rehearsal" instead of "Paper money" and every pool page shows the rehearsals' ledgers, trades and forecasts. Off from go-live (7 Dec) |
| Open now (Intraday) | The live file: each open intraday position at its live price, with its profit or loss so far |
| Forecasts (Intraday, Swing and Long-term) | `appdata/forecast.py` at 20:05 IST: a Databricks `ai_forecast` (version 2, 80% band) for each AI intraday trade actually taken (from 14 Dec; vetoed or expired signals get none: the 16:10 replay covers them), each swing and long-term proposal and holding, and the ★ best shadow's picks; the first row's chart is open; tap a row for its chart (price, the forecast made when it was proposed, the latest one, the band, stop and target). An intraday trade's forecast appears after the 20:05 run (until 14 Dec it was made live, with a Telegram line) |
| Shadows (Stocks) | The dashboard's Shadows page as three cards: the scoreboard (`shadow_board.sql`; ‹ All / Intraday / Swing / Long-term › and ‹ Total / Last day ›: Total is the sum of every day's net, Last day is that day's net, from the intraday trades or the change in a swing or long-term ledger's value; best first, ★ always on the best total; tap for per trade, luck line, the rule for a swing or long-term shadow what it holds now (`shadow_holdings.sql`: stock with its Upstox link, quantity at the buy price, latest price, gain %; from 18 Dec), and, for an intraday shadow, its trades of the last 10 days from `shadow_trades.sql` (30 days until 18 Dec, cut to keep the phone's file small): stock, long or short, in and out times, exit reason, net ₹ and R, top 5 + Show all), intraday shadows by day (`shadow_intraday.sql`; tap a day for each shadow) and what each shadow does (‹ family ›). Rules are spelled out from `docs/STRATEGIES.md` by `shadows/rules.py` (in the data file as `rules`) |
| P&L totals (from 24 Dec) | Every P&L total counts from 14 Dec (`PNL_FROM` in `app/index.html`), the first day every intraday shadow ran: the real vs shadows charts, the shadows' Total and ★, the pool scoreboards, each pool's return and the portfolio vs NIFTYBEES chart. Ledgers and pools count from their value on 11 Dec |
| Forecast check (Scorecard) | `forecast_check.sql` and `forecast_trades.sql`: per pool, the proposal-day forecast against what happened over the last 30 days (direction right, inside the band, band width, typical miss, beat "no change", forecast vs AI), shown from 20 scored forecasts. The trading AI never reads forecasts (`tests/test_forecast.py`) |

The Intraday rules card shows today's limits only: there is no record of past limit changes yet (a "ladder" of versions
needs each change logged, which can start at a review).

A test (`tests/test_app_export.py`) checks that every dataset the page reads has a query file, and that every
market value it shows is fetched.

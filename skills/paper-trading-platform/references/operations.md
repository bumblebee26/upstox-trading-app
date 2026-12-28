# Running it

Worked example: [OPERATIONS.md](https://github.com/bumblebee26/upstox-trading-app/blob/main/docs/OPERATIONS.md) and
[TELEGRAM.md](https://github.com/bumblebee26/upstox-trading-app/blob/main/docs/TELEGRAM.md).

## A trading day (NSE, India time)

| Time | Job |
|---|---|
| 08:40 | Morning brief: markets, results due, big deals |
| 08:58-12:25 and 12:27-15:20 | The AI's session, in two halves to stay inside job time limits |
| Every minute | Chat bot answers when no session is running |
| Every 5 minutes | Safety net: warns if a session goes quiet, closes what a dead one left open |
| 16:10 | Shadows trade the day; every signal is replayed |
| Evening | Exchange files, analytics, app data, then decisions for the slower pools |

Each job asks the holiday calendar first and stops on a holiday, claims its slot so that a second start does nothing, and
runs only inside its time window.

## Alerts

- A failed job sends one message with the reason in plain words. Silence must mean "fine".
- One failing chat command must not block the ones after it.
- When an outside service fails again and again, pause and keep the last good data. Don't present old data as today's.
- Give the user commands to pause, stop and close a position that work even when no session is running.

## Lessons

Every two weeks the AI may write a few lessons from recent trades. Keep them on a leash:

- each needs at least 5 trades behind it, and names its condition;
- it expires after 6 weeks unless found again;
- it is scored on the trades it stopped, and dropped if those would have made money;
- it can't change limits, sizes or stops, and the user can remove it with one tap;
- no lesson on clock time alone: with few trades there is always a "bad hour".

Code: [lessons.py](https://github.com/bumblebee26/upstox-trading-app/blob/main/trader/lessons.py).

## Reviews

Hold them on fixed dates, about monthly.

1. Compare each pool with its shadows and benchmark from one common start date.
2. Compare the trades the AI took with those it vetoed.
3. Decide limit changes, and record each with its date, reason and place in the code
   ([example register](https://github.com/bumblebee26/upstox-trading-app/blob/main/docs/DECISIONS.md)).
4. List one-off jobs and retired code; remove what the user picks.
5. Bring the docs up to date.

Between reviews, fix bugs but leave the rules alone. A bug fix that changes past results needs a note of the date from
which results count.

## Cost

- Never download whole files just to see whether they are current; keep a small index of what each one holds.
- Reading data out of the cloud costs more than storing it. Get the user's OK before a job that moves a lot.
- Keep other heavy AI work out of market hours if it shares the trader's usage limit.
- Set a billing alert on the first day.

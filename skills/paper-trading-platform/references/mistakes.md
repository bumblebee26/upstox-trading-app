# Mistakes to avoid

All of these happened in the worked example. The full list is in
[TROUBLESHOOTING.md](https://github.com/bumblebee26/upstox-trading-app/blob/main/docs/TROUBLESHOOTING.md).

## Results that were too good, or wrong

| What was seen | Cause | Guard |
|---|---|---|
| One trade showed +47R; vetoes seemed to have saved 272R | Results were measured on the signal's narrow stop, not the wider one the trade really had | One stop everywhere: live, shadow, replay and report |
| The chosen exit rule did badly live | It was picked on shadows with narrower stops than live trades | Test a rule only under live conditions, and count results from the day they match |
| Fills looked better than possible | The fill used the price that triggered the signal | Fill at the next bar's open plus spread and slippage |
| Backtest looked worse than live | The offline cost formula was out of date | Check it against the broker's own charges now and then |
| A holiday had prices | The exchange served the previous day's files again | Check the date inside each file, not only its name |
| A strategy led the table | Strategies were totalled from different start dates | One start date for every total |

When a number is surprisingly good, trace one trade by hand from signal to result before believing it.

## No trades at all

Early on, almost every signal was refused because tight stops made costs too large a share of the risk. The fix was the
cost floor in [trading](trading.md). Loosening the cost limit would have hidden the problem and lost money.

## Things that broke

| What was seen | Cause | Guard |
|---|---|---|
| A $19 storage bill | An hourly check downloaded every history file, 246 GB in all | Read a small index instead |
| The bot stopped answering | It couldn't save a file, crashed, and retried the same message for ever | Report a failed command and move on; test each write permission |
| Analytics off for a whole day | One brief failure was treated like the daily quota running out | Stop for the day only on a quota message; otherwise pause an hour |
| An AI job failed with "Argument list too long" | Two weeks of data was passed as a command argument | Send long prompts on standard input |
| "Results due today" was always empty | The exchange's live calendar starts tomorrow | Save it the evening before; be suspicious of a list that is always empty |
| The app hung while loading | A large file was sent uncompressed | Compress, split, and show the last saved copy |
| A scheduled job never ran | It wasn't on the starter's list of allowed jobs | A test that every scheduled job is allowed |

## Habits that prevent most of these

- Write the test first for anything touching money, dates or limits.
- Replay one recorded real day in the automatic checks.
- Rehearse for a few days with every write kept apart before calling it live.
- After fixing a bug in one place, search for the same assumption elsewhere. The narrow-stop error was fixed three times.

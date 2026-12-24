"""The day's type, from facts known before 09:15 (review 2, 24 Dec; owner: 8 types). The shadows record it each day
and the backtest labels its history with it, so each strategy can be ranked per type of day without hindsight.

  Gap up / Gap down     Nifty 50 opens more than 0.7% above / below the previous close
  Trend up / down       otherwise: the previous close above / below its 20-day average, and that average rising /
                        falling; Flat when neither
  calm / nervous        India VIX's previous close at or below / above its own 20-day average
"""
from datetime import date

GAP_PCT = 0.7
TREND_DAYS = 20
TYPES = ("Gap up", "Gap down", "Trend up, calm", "Trend up, nervous", "Trend down, calm", "Trend down, nervous",
         "Flat, calm", "Flat, nervous")
TUESDAY_EXPIRY_FROM = date(2025, 9, 1)  # NSE's weekly Nifty expiry moved from Thursday to Tuesday


def _avg(xs):
    return sum(xs) / len(xs)


def day_type(nifty_closes, nifty_open, vix_closes):
    """One of TYPES, or None without enough history. nifty_closes and vix_closes: daily closes before the day,
    oldest first; nifty_open: the day's 09:15 open."""
    if len(nifty_closes) < TREND_DAYS + 1 or not nifty_open:
        return None
    prev = nifty_closes[-1]
    gap = (nifty_open / prev - 1) * 100
    if gap > GAP_PCT:
        return "Gap up"
    if gap < -GAP_PCT:
        return "Gap down"
    if len(vix_closes) < TREND_DAYS:
        return None
    avg, avg_before = _avg(nifty_closes[-TREND_DAYS:]), _avg(nifty_closes[-TREND_DAYS - 1:-1])
    trend = ("Trend up" if prev > avg and avg > avg_before else
             "Trend down" if prev < avg and avg < avg_before else "Flat")
    return f"{trend}, {'nervous' if vix_closes[-1] > _avg(vix_closes[-TREND_DAYS:]) else 'calm'}"


def expiry(day):
    """The weekly Nifty expiry day (Thursday, then Tuesday from 1 Sep 2025).
    shortcut: an expiry moved by a holiday isn't followed; fine for a flag in a report, not for trading on it."""
    return day.weekday() == (1 if day >= TUESDAY_EXPIRY_FROM else 3)

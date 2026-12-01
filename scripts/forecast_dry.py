"""Temporary dry run (removed before the PR): the daily forecast SELECT on two stocks, nothing saved."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from appdata import forecast, sql  # noqa: E402

day = date(2026, 12, 1)
items = [{"pool": "swing", "source": "ai", "ref": "INFY t", "symbol": "INFY", "side": "BUY", "stop": 1500.0, "target": 1700.0},
         {"pool": "long_term", "source": "shadow", "ref": "L01 t", "symbol": "TCS", "side": "BUY", "stop": None, "target": None}]
q = forecast.daily_sql(day, items).split("\n", 1)[1]  # without the INSERT line
rows = sql.query(q, max_wait=900)
print("daily rows:", len(rows), "first:", rows[:2], "last:", rows[-1:])
print("newest close day:", sql.query("SELECT max(day) AS day FROM upx.silver.nse_eq_daily"))
print("points:", sql.query("SELECT pool, source, symbol, step, last_step, x, start_price, forecast, lower, upper, actual, point FROM upx.gold.forecast_points ORDER BY step LIMIT 3"))

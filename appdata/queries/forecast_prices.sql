-- Daily closes of the last 60 days for the swing and long-term stocks with a forecast, for the trade charts.
SELECT e.symbol, e.day, e.close
FROM upx.silver.nse_eq_daily e
WHERE e.series = 'EQ' AND e.day >= date_sub(current_date(), 60)
  AND e.symbol IN (SELECT symbol FROM upx.gold.forecasts WHERE unit = 'day' AND made_on >= date_sub(current_date(), 30))
ORDER BY e.symbol, e.day

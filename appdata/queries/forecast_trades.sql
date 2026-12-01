-- Each scored proposal of the last 30 days: the forecast at its last step (intraday exit, swing day 10,
-- long-term day 20) against the actual price, newest first.
SELECT made_on, pool, source, symbol, side, start_price, forecast, lower, upper, actual, in_band, err_pct, dir_right
FROM upx.gold.forecast_points
WHERE first AND step = last_step AND actual IS NOT NULL AND NOT action AND made_on >= date_sub(current_date(), 30)
ORDER BY made_on DESC, pool, symbol
LIMIT 200

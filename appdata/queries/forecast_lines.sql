-- The forecast lines for each trade's chart: the one made when it was proposed and the latest one, for items
-- forecast in the last 30 days.
SELECT pool, source, ref, symbol, side, stop, target, start_price, start_at, made_on, first, latest, unit, step,
       x, forecast, lower, upper, actual
FROM upx.gold.forecast_points
WHERE (first OR latest) AND (pool, source, ref) IN (
  SELECT pool, source, ref FROM upx.gold.forecasts GROUP BY pool, source, ref
  HAVING max(made_on) >= date_sub(current_date(), 30))
ORDER BY pool, source, ref, made_on, step

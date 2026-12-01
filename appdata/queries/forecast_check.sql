-- Forecast check (Scorecard): the forecast made when each trade was proposed against what happened, per pool and
-- point (intraday 30 min, 1 hour and at exit; swing and long-term day 1, 5, 10 and 20), last 30 days. Days with a
-- split or bonus issue are left out. For comparison only: the trading AI never sees forecasts.
SELECT pool, point, min(ord) AS ord, count(*) AS n,
       round(avg(CASE WHEN dir_right THEN 100.0 ELSE 0 END), 1) AS dir_pct,
       round(avg(CASE WHEN in_band THEN 100.0 ELSE 0 END), 1) AS band_pct,
       round(avg(width_pct), 2) AS width_pct,
       round(percentile(err_pct, 0.5), 2) AS miss_pct,
       round(percentile(naive_pct, 0.5), 2) AS naive_pct,
       round(avg(CASE WHEN beat THEN 100.0 ELSE 0 END), 1) AS beat_pct,
       sum(CASE WHEN ai_dir IS NOT NULL AND fc_dir <> ai_dir THEN 1 ELSE 0 END) AS disagreed,
       sum(CASE WHEN ai_dir IS NOT NULL AND fc_dir <> ai_dir AND fc_dir = act_dir THEN 1 ELSE 0 END) AS forecast_right,
       sum(CASE WHEN ai_dir IS NOT NULL AND fc_dir <> ai_dir AND ai_dir = act_dir THEN 1 ELSE 0 END) AS ai_right
FROM upx.gold.forecast_points
WHERE first AND actual IS NOT NULL AND NOT action AND point IS NOT NULL AND made_on >= date_sub(current_date(), 30)
GROUP BY pool, point
ORDER BY pool, ord

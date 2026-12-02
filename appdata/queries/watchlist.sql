-- The morning brief's watchlist (gold.watchlist): the last day's liquid stocks with unusual volume, a big move or a
-- 52-week high or low, best score first. Context only, not advice.
SELECT day, symbol, close, move_pct, volume_x, trend, near_high, near_low, avg_20d, avg_50d, avg_200d, high_52w, low_52w,
       avg_turnover_cr, score, reason
FROM upx.gold.watchlist ORDER BY score DESC, symbol

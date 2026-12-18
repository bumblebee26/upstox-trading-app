-- What each swing and long-term shadow holds on its latest day: stock, quantity, buy price and latest price
-- (a JSON list; saved from 18 Dec). The Shadows tab lists them when a shadow is tapped.
SELECT day, shadow, stocks
FROM upx.silver.shadow_ledgers
WHERE stocks IS NOT NULL AND day = (SELECT MAX(day) FROM upx.silver.shadow_ledgers)

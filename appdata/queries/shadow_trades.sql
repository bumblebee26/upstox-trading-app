-- Each intraday shadow's trades of the last 30 days, newest first: the Shadows tab lists a shadow's trades when tapped.
-- shortcut: 30 days keeps the phone's data file small (about 5,000 rows); page by shadow if more history is needed.
SELECT day, variant, symbol, side, substr(entry_time, 12, 5) AS entry_at, substr(exit_time, 12, 5) AS exit_at, entry,
       exit_price, exit_reason, qty, net_rs, r
FROM upx.silver.shadow_trades WHERE day >= date_sub(current_date(), 30) ORDER BY day DESC, entry_time DESC

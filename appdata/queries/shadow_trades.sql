-- Each intraday shadow's trades of the last 10 days, newest first: the Shadows tab lists a shadow's trades when tapped.
-- Only the columns the app and dashboard show (18 Dec: 30 days and every column made the phone's file 3.4 MB).
-- shortcut: 10 days keeps the file small (about 1,500 rows); page by shadow if more history is needed.
SELECT day, variant, symbol, side, substr(entry_time, 12, 5) AS entry_at, substr(exit_time, 12, 5) AS exit_at,
       exit_reason, net_rs, r
FROM upx.silver.shadow_trades WHERE day >= date_sub(current_date(), 10) ORDER BY day DESC, entry_time DESC

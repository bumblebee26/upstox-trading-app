-- Every intraday signal (from 14 Dec; earlier: every review): the setup, its exit rule, taken or vetoed with the
-- fact, and what happened (Scorecard: AI calls and Reviewed trades).
SELECT day, time, symbol, side, setup, exit_rule, decision, skip_why, net_rs, result, result_r
FROM upx.gold.review_log
WHERE day >= current_date() - INTERVAL 90 DAYS
ORDER BY day DESC, time DESC

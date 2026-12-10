-- Every intraday review: council vs the trade's bar, the decision and what happened (Scorecard: Reviewed trades).
SELECT day, time, symbol, side, setup, council_yes_pct, ai_yes_pct, break_even_pct, take_from_pct, rr, cost_r,
       decision, skip_why, net_rs, result, result_r
FROM upx.gold.review_log
WHERE day >= current_date() - INTERVAL 90 DAYS
ORDER BY day DESC, time DESC

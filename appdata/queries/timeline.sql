-- Who took how long on each trade (last 90 days), for trades taken the current way: from code's signal, with no
-- council step (those had an "AI deciding" time; the council was removed on 14 Dec).
SELECT trade_date, pool, symbol, review_id, net_rs, approval, approval_s, placing_s, fill_s, fill_cost_r, hold_min, total_min
FROM upx.gold.trade_timeline WHERE trade_date >= date_sub(current_date(), 90) AND ai_decide_s IS NULL

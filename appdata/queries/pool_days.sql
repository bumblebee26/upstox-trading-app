-- Each real pool's balance per day (last 400 days): the P&L blocks, Each pool and the P&L charts. value is the
-- balance plus holdings at that day's close (swing and long-term); the balance where no value was saved.
SELECT day, pool, balance, coalesce(value, balance) AS value, starting_capital, realized_today, open_positions
FROM upx.silver.pool_days WHERE day >= date_sub(current_date(), 400) ORDER BY day

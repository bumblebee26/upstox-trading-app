"""upx-market, gold: big deals, data freshness across all three pipelines, and the morning brief's watchlist."""
from pyspark import pipelines as dp
from pyspark.sql import functions as F


def table(name):
    return spark.read.table(name)  # noqa: F821 (spark is given by the pipeline)


@dp.materialized_view(name="gold.deals_board",
                      comment="NSE bulk and block deals of ₹1 crore and more in the last 30 days.")
def deals_board():
    return (table("silver.deals").where((F.col("value_rs") >= 1e7) &
                                        (F.col("day") >= F.date_sub(F.current_date(), 30)))
            .select("day", "kind", "symbol", "client", "side", "qty", "price",
                    F.round(F.col("value_rs") / 1e7, 2).alias("value_cr")))


@dp.materialized_view(name="gold.data_freshness",
                      comment="The newest day each source has reached, to spot a job that stopped.")
def data_freshness():
    sources = [("journal", "upx.silver.trade_events", "trade_date"), ("pools", "upx.silver.pool_days", "day"),
               ("shadow trades", "upx.silver.shadow_trades", "day"), ("shadow status", "upx.silver.shadow_status", "day"),
               ("shadow ledgers", "upx.silver.shadow_ledgers", "day"), ("NSE bhavcopy", "silver.nse_eq_daily", "day"),
               ("NSE deals", "silver.deals", "day")]
    out = None
    for name, tbl, col in sources:
        row = table(tbl).agg(F.max(col).alias("newest_day")).select(F.lit(name).alias("source"), "newest_day")
        out = row if out is None else out.unionByName(row)
    return out


# The morning brief's watchlist (owner, 2 Dec): the last day's liquid stocks (₹50 crore+ a day, priced ₹50+) with
# unusual volume, a 3%+ move or a close at a 52-week high or low, each with its trend against the 20, 50 and
# 200-day averages and a reason in words. Prices are NSE's raw closes, not adjusted for splits and bonuses, so a
# stock whose official previous close differs from our last close by over 2% in the past year (a split, bonus or
# big dividend) is left out rather than shown a false breakdown (council review, 2 Dec). The export keeps the
# Nifty 500 members for the brief. Context only, never advice; the trading agents don't read it before the
# review on Thursday 24 Dec at 21:30 (moved from 18 Dec, then from 26–27 Dec).
WATCHLIST_SQL = """
WITH d AS (
  SELECT day, symbol, close, high, low, prev_close, volume, turnover_rs,
         LAG(close) OVER (PARTITION BY symbol ORDER BY day) AS last_close,
         ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY day DESC) AS n
  FROM silver.nse_eq_daily WHERE series = 'EQ'
),
s AS (
  SELECT symbol,
         MAX(CASE WHEN n = 1 THEN day END) AS day,
         MAX(CASE WHEN n = 1 THEN close END) AS close,
         MAX(CASE WHEN n = 1 THEN prev_close END) AS prev_close,
         MAX(CASE WHEN n = 1 THEN volume END) AS volume,
         AVG(CASE WHEN n BETWEEN 2 AND 21 THEN volume END) AS avg_volume_20d,
         AVG(CASE WHEN n <= 20 THEN turnover_rs END) AS avg_turnover_20d,
         AVG(CASE WHEN n <= 20 THEN close END) AS avg_20d,
         AVG(CASE WHEN n <= 50 THEN close END) AS avg_50d,
         AVG(CASE WHEN n <= 200 THEN close END) AS avg_200d,
         MAX(CASE WHEN n <= 250 THEN high END) AS high_52w,
         MIN(CASE WHEN n <= 250 THEN low END) AS low_52w,
         COUNT(CASE WHEN n <= 250 THEN 1 END) AS days,
         MAX(CASE WHEN n <= 250 AND last_close > 0 AND ABS(prev_close / last_close - 1) > 0.02 THEN 1 ELSE 0 END) AS price_break
  FROM d WHERE n <= 251 GROUP BY symbol
),
f AS (
  SELECT *, volume / avg_volume_20d AS volume_x, (close / prev_close - 1) * 100 AS move_pct,
         close >= 0.98 * high_52w AS near_high, close <= 1.02 * low_52w AS near_low,
         CASE WHEN close > avg_20d AND avg_20d > avg_50d AND avg_50d > avg_200d THEN 'up'
              WHEN close < avg_20d AND avg_20d < avg_50d AND avg_50d < avg_200d THEN 'down' ELSE 'mixed' END AS trend
  FROM s
  WHERE day = (SELECT MAX(day) FROM s) AND days >= 200 AND price_break = 0
    AND avg_turnover_20d >= 5e8 AND close >= 50 AND avg_volume_20d > 0 AND prev_close > 0
)
SELECT day, symbol, ROUND(close, 2) AS close, ROUND(move_pct, 2) AS move_pct, ROUND(volume_x, 1) AS volume_x, trend,
       near_high, near_low, ROUND(avg_20d, 2) AS avg_20d, ROUND(avg_50d, 2) AS avg_50d, ROUND(avg_200d, 2) AS avg_200d,
       ROUND(high_52w, 2) AS high_52w, ROUND(low_52w, 2) AS low_52w, ROUND(avg_turnover_20d / 1e7) AS avg_turnover_cr,
       ROUND(LEAST(volume_x, 5) + LEAST(ABS(move_pct), 5) + CASE WHEN near_high OR near_low THEN 2 ELSE 0 END, 2) AS score,
       concat_ws('; ',
         CASE WHEN volume_x >= 2 THEN concat('volume ', CAST(ROUND(volume_x, 1) AS STRING), '× its 20-day average') END,
         CASE WHEN ABS(move_pct) >= 3 THEN concat(CASE WHEN move_pct > 0 THEN 'up ' ELSE 'down ' END, CAST(ROUND(ABS(move_pct), 1) AS STRING), '% on the day') END,
         CASE WHEN near_high THEN 'at its 52-week high' WHEN near_low THEN 'at its 52-week low' END,
         CASE WHEN trend = 'up' THEN 'above its 20, 50 and 200-day averages' WHEN trend = 'down' THEN 'below its 20, 50 and 200-day averages' END
       ) AS reason
FROM f
WHERE volume_x >= 2 OR ABS(move_pct) >= 3 OR near_high OR near_low
ORDER BY score DESC, symbol
LIMIT 50
"""


@dp.materialized_view(name="gold.watchlist",
                      comment="The last day's liquid stocks with unusual volume, a 3%+ move or a 52-week high/low, "
                              "ranked, with a reason; stocks with a split or bonus in the past year are left out.")
def watchlist():
    return spark.sql(WATCHLIST_SQL)  # noqa: F821

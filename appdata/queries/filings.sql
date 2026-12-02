-- NSE filings of the last 3 days (Explore's "In the news"). NSE's filing time is India time; filed_at carries
-- its +05:30 so nothing downstream has to assume it.
SELECT f.symbol, date_format(f.filed_at, "yyyy-MM-dd'T'HH:mm:ss'+05:30'") AS filed_at, f.what, f.detail, f.link
FROM upx.silver.filings f
WHERE f.filed_at >= date_sub(current_date(), 3) ORDER BY f.filed_at DESC

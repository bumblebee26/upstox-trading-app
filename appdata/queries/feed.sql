-- The last 300 Telegram messages (TFeed tab), newest first. sent_at is India time with its +05:30 (the table
-- keeps the moment; the warehouse would show it in UTC).
SELECT date_format(from_utc_timestamp(f.sent_at, 'Asia/Kolkata'), "yyyy-MM-dd'T'HH:mm:ss'+05:30'") AS sent_at,
       f.message_id, f.text, f.reply_to
FROM upx.silver.feed f ORDER BY f.sent_at DESC LIMIT 300

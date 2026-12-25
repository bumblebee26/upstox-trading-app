"""trader.brief: the 08:40 morning brief (context only, not advice): market, overnight, today, stocks to watch."""
import json
import re
import tempfile
import unittest
from datetime import datetime

from core import storage
from trader import brief

US = {"^GSPC": [("2026-11-25", 6000.0), ("2026-11-26", 6025.2)], "IXIX": [("2026-11-25", 21000.0), ("2026-11-26", 21184.8)],
      "^N225": [("2026-11-26", 50000.0), ("2026-11-27", 49845.0)]}


class FakeUx:
    def instruments(self):
        return {"eq": {}, "index": {"Nifty 50": "NSE_INDEX|Nifty 50", "India VIX": "NSE_INDEX|India VIX"}}

    def quotes(self, keys):
        return {"NSE_INDEX|Nifty 50": {"last_price": 24500.0, "net_change": -73.5, "timestamp": "2026-11-26T15:30:00+05:30"},
                "BSE_INDEX|SENSEX": {"last_price": 80000.0, "net_change": 80.0, "timestamp": "2026-11-26T15:30:00+05:30"},
                "NSE_INDEX|India VIX": {"last_price": 13.25, "net_change": 0.4, "timestamp": "2026-11-26T15:30:00+05:30"}}

    def historical_candles(self, key, unit, interval, start, end):
        return [{"ts": d + "T00:00:00+05:30", "close": c} for d, c in US[key.split("|")[1]]]

    def flows(self, who, data_type, interval="1D", start=None):
        # Upstox's real shape: newest first, amounts in ₹ crore, the day as a timestamp (26 Nov, then 25 Nov)
        newest = {"fii": (900.0, 2134.0), "dii": (2500.0, 265.0)}[who]
        return {"NSE_EQ|CASH": [
            {"time_stamp": 1795631400000, "buy_amount": newest[0], "sell_amount": newest[1]},
            {"time_stamp": 1795545000000, "buy_amount": 1.0, "sell_amount": 99999.0}]}

    def holidays(self):
        return []


ADRS = {"INFY": {"2026-11-25": 20.0, "2026-11-26": 20.42}, "HDB": {"2026-11-25": 70.0, "2026-11-26": 69.58}}


def get(method, url, **kw):
    if "ibja" in url:
        return ("27/11/2026 125316 124814 114789 93987 73310 153275 47540 "
                "27/11/2026 126299 125793 115690 94724 73885 154300 47740").encode()
    if "coinbase" in url:
        return json.dumps({"data": {"rates": {"INR": "89.6512"}}}).encode()
    raise OSError("offline")


class BriefTest(unittest.TestCase):
    def setUp(self):
        self.store = storage.Local(tempfile.mkdtemp())
        deal = {"day": "2026-11-26", "symbol": "ABC", "client": "BIG FUND LLP", "side": "BUY", "qty": 1_000_000, "price": 450.0}
        storage.put_json("nse/2026-11-26/bulk.json", [deal, deal,  # NSE lists some deals twice: shown once
            {"day": "2026-11-26", "symbol": "ABC", "client": "BIG FUND LLP", "side": "BUY", "qty": 500_000, "price": 452.0},
            {"day": "2026-11-26", "symbol": "XYZ", "client": "SMALL", "side": "SELL", "qty": 1000, "price": 50.0}], store=self.store)
        storage.put_json("nse/2026-11-26/block.json", [deal], store=self.store)  # the same deal in both lists
        storage.put_json("brief/watchlist.json", {"day": "2026-11-26", "rows": [
            {"symbol": "TCS", "reason": "volume 3.0× its 20-day average"}, {"symbol": "INFY", "reason": "at its 52-week high"},
            {"symbol": "ABC", "reason": "up 4.0% on the day"}] + [{"symbol": f"S{i}", "reason": "x"} for i in range(4)]},
            store=self.store)
        # NSE's calendar starts at tomorrow, so today's results come from the one saved the evening before
        storage.put_json("nse/2026-11-26/calendar.json", [
            {"symbol": s, "purpose": "Financial Results", "day": "2026-11-27"} for s in ("TCS", "INFY", "A", "B", "C", "D")] + [
            {"symbol": "LATER", "purpose": "Financial Results", "day": "2026-11-28"},
            {"symbol": "DIV", "purpose": "Dividend", "day": "2026-11-27"}], store=self.store)
        self.sent = []

    def go(self, now=datetime(2026, 11, 27, 8, 40), **kw):
        args = dict(now=now, store=self.store, ux=FakeUx(), tg=type("T", (), {"send": staticmethod(lambda text, **k: self.sent.append(text))}),
                    get=get, yahoo=lambda sym: ADRS[sym] if sym in ADRS else (_ for _ in ()).throw(OSError("Yahoo down")))
        args.update(kw)
        return brief.run(**args)

    def test_message(self):
        out = self.go()
        text = self.sent[0]
        self.assertEqual(out["results_today"], 6)
        self.assertTrue(text.startswith("🌅 Fri 27 Nov\nContext only, not advice."))
        self.assertIn("Nifty 24,500 (-0.30% on 26 Nov) · Sensex 80,000 (+0.10%)", text)
        self.assertIn("India VIX 13.25, calm (under 15) · the code's risk today: 0.5% a trade", text)
        self.assertIn("FII -₹1,234 cr · DII +₹2,235 cr (26 Nov)", text)
        self.assertIn("S&P 500 +0.42% (26 Nov) · Nasdaq 100 +0.88% (26 Nov) · Nikkei 225 -0.31% (27 Nov)", text)
        self.assertIn("USD/INR ₹89.65 · Gold 999 ₹12,630/g (IBJA, 27 Nov)", text)
        self.assertIn("ADRs (26 Nov, US): INFY +2.10% · HDFCBANK (HDB) -0.60%", text)  # Yahoo failing for the others leaves them out
        self.assertIn("Results today (6): TCS, INFY, A, B, C +1 more", text)
        self.assertIn("ABC: BIG FUND LLP bought ₹68 cr (2 deals)", text)  # the duplicate counted once, the two real deals joined
        self.assertNotIn("XYZ", text)  # under ₹1 crore
        self.assertIn("Stocks to watch (from 26 Nov's close)\n1. TCS: volume 3.0× its 20-day average; results today", text)
        self.assertIn("2. INFY: at its 52-week high; results today; ADR +2.10%", text)
        self.assertIn("3. ABC: up 4.0% on the day; big deal: bought ₹68 cr", text)
        self.assertIn("+2 more in the app (Markets)", text)
        self.assertIn("Read: overnight US up; VIX calm; Nifty fell 0.30% on 26 Nov.", text)
        saved = storage.get_json("brief/2026-11-27.json", store=self.store)
        self.assertEqual(saved["text"], text)
        self.assertEqual([w["symbol"] for w in saved["watch"]][:3], ["TCS", "INFY", "ABC"])
        self.assertEqual(saved["vix"], {"value": 13.25, "level": "calm", "risk_pct": 0.5})

    def test_the_intraday_notes(self):
        notes = brief.today_notes(self.store, datetime(2026, 11, 27).date())
        self.assertEqual(notes["TCS"], ["results due today"])
        self.assertEqual(notes["ABC"], ["big deal 26 Nov: BIG FUND LLP bought ₹68 cr"])
        self.assertFalse({"LATER", "DIV", "XYZ"} & set(notes))  # another day, not results, under ₹1 crore

    def test_a_failing_section_leaves_the_rest(self):
        class Broken(FakeUx):
            def historical_candles(self, *a):
                raise RuntimeError("Upstox said 500")
        storage.put_json("brief/watchlist.json", {"day": "2026-11-20", "rows": [{"symbol": "OLD", "reason": "x"}]}, store=self.store)
        self.go(ux=Broken(), get=lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
        text = self.sent[0]
        self.assertNotIn("S&P 500", text)
        self.assertNotIn("Gold 999", text)
        self.assertNotIn("OLD", text)  # a watchlist older than the last session is not shown
        self.assertIn("Nifty 24,500", text)

    def test_a_pre_open_quote_stamped_today_is_yesterdays_session(self):
        class PreOpen(FakeUx):  # before 09:15 Upstox stamps the index quote with today's time (3 Dec 2026)
            def quotes(self, keys):
                q = FakeUx.quotes(self, keys)
                for v in q.values():
                    v["timestamp"] = "2026-11-27T08:39:00+05:30"
                return q
        self.go(ux=PreOpen())
        text = self.sent[0]
        self.assertIn("Nifty 24,500 (-0.30% on 26 Nov)", text)
        self.assertIn("1. TCS:", text)  # 26 Nov's watchlist is still the latest session's

    def test_the_last_session_skips_weekends_and_holidays(self):
        hol = [{"date": "2026-11-27", "holiday_type": "TRADING_HOLIDAY", "closed_exchanges": ["NSE"]}]
        self.assertEqual(brief.last_session(datetime(2026, 11, 30).date(), hol).isoformat(), "2026-11-26")
        self.assertEqual(brief.last_session(datetime(2026, 12, 3).date(), []).isoformat(), "2026-12-02")

    def test_the_vix_levels_are_the_o1_ranges(self):
        self.assertEqual([brief.vix_level(v)[0] for v in (12, 15, 19.99, 20, 25, 31)],
                         ["calm", "normal", "normal", "nervous", "fearful", "fearful"])
        doc = (brief.Path(brief.__file__).resolve().parent.parent / "docs" / "STRATEGIES.md").read_text()
        self.assertIn("under 15 calm, 15-20 normal, 20-25 nervous, over 25 fearful", doc)
        self.assertTrue(re.search(r"\b25\b", str(brief.VIX_LEVELS)))

    def test_quiet_on_closed_days(self):
        self.assertIn("skipped", brief.run(now=datetime(2026, 11, 28, 8, 40), store=storage.Local(tempfile.mkdtemp()),
                                           ux=FakeUx(), tg=None))


if __name__ == "__main__":
    unittest.main()

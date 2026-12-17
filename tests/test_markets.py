"""appdata/markets.py: today's market values for the app, each with its change from the previous saved day."""
import json
import unittest
from datetime import date

from appdata import markets

IBJA = ("Gold rate daily opening and closing rates for India 999 Purity 12630 (1 Gram) 995 Purity 12579 (1 Gram) "
        "Previous Dates Rate Karat/Purity AM PM 999 995 916 750 585 Silver 999 Platinum 999 "
        "27/11/2026 125316 124814 114789 93987 73310 153275 47540 26/11/2026 122982 122490 112652 92237 71944 146933 45577 "
        "999 995 916 750 585 Silver 999 Platinum 999 "
        "27/11/2026 126299 125793 115690 94724 73885 154300 47740 26/11/2026 122641 122150 112339 91981 71745 147347 46800 "
        "*Gold rates per 10gm & Silver rate per 1kg")
PETROL = ("Petrol price in Mumbai on Saturday , 28 November 2026 , stands at ₹ 111.21 per litre. Compared to 1 week&#x27;s "
          "ago price of ₹ 111.21 on 21 November 2026")
CNG = "CNG price in Mumbai on Saturday , 28 November 2026 , stands at ₹ 91.50 per kg. Compared to 1 weeks"


class ParseTest(unittest.TestCase):
    def test_ibja_takes_the_latest_day_and_the_closing_pm_rates(self):
        self.assertEqual(markets.parse_ibja(IBJA), {"gold999": (12629.9, "2026-11-27"), "silver999": (154300.0, "2026-11-27")})

    def test_fuel_price_and_its_day(self):
        self.assertEqual(markets.parse_fuel(PETROL), (111.21, "2026-11-28"))
        self.assertEqual(markets.parse_fuel(CNG), (91.5, "2026-11-28"))

    def test_an_unexpected_page_raises(self):
        with self.assertRaises(ValueError):
            markets.parse_fuel("Prices are not available")
        with self.assertRaises(ValueError):
            markets.parse_ibja("maintenance")


class FetchTest(unittest.TestCase):
    def fetch(self, method, url, **kw):
        if "ibjarates" in url:
            return IBJA.encode()
        if "coinbase" in url:
            raise OSError("down")
        if "moneyconvert" in url:
            return b'{"rates": {"INR": 92.96}, "ts": "2026-11-28T09:25:01Z"}'
        if "petrol" in url or "diesel" in url:
            return PETROL.encode()
        if "cng" in url:
            return CNG.encode()
        if "massive" in url:
            assert kw.get("log_url") and "k3y" not in kw["log_url"], "the key must stay out of logs"
            return b'{"results": [{"T": "ACN", "c": 268.4, "t": 1795755600000}]}'
        raise AssertionError(url)

    def quotes(self, keys):
        return {"NSE_INDEX|Nifty 50": {"last_price": 25607.2, "timestamp": "2026-11-28T15:37:22.251+05:30"},
                "BSE_INDEX|SENSEX": {"last_price": 84328.59, "timestamp": "2026-11-28T15:37:22.251+05:30"}}

    def test_each_source_or_nothing_and_usd_falls_back_to_moneyconvert(self):
        vals, failed = markets.fetch_all(fetch=self.fetch, quotes=self.quotes, massive_key=lambda: "k3y")
        self.assertEqual(vals["usdinr"], {"value": 92.96, "as_of": "2026-11-28", "source": "MoneyConvert"})
        self.assertEqual(vals["nifty50"]["value"], 25607.2)
        self.assertEqual(vals["gold999"]["source"], "IBJA")
        self.assertEqual(vals["cng"]["value"], 91.5)
        self.assertEqual(vals["acn"], {"value": 268.4, "as_of": "2026-11-27", "source": "Massive"})
        self.assertNotIn("vix", vals)  # no quote came back for it
        self.assertEqual(failed, ["vix"])


class FuelCheckTest(unittest.TestCase):
    """16 Dec: Upstox's Mumbai page said petrol ₹113.18 while pumps and Goodreturns said ₹111.21."""
    GOOD = "<p>Today&#x27;s petrol price in Mumbai stands at <b>₹111.21</b> per litre.</p>"

    def fetch(self, upstox_page, good_page):
        def f(method, url, **kw):
            if url.startswith("https://www.goodreturns.in/"):
                if good_page is None:
                    raise OSError("down")
                return good_page.encode()
            if url.startswith("https://upstox.com/"):
                return upstox_page.encode()
            raise OSError("not needed here")
        return f

    def petrol(self, upstox_page, good_page):
        vals, _ = markets.fetch_all(fetch=self.fetch(upstox_page, good_page), quotes=lambda k: {},
                                    massive_key=lambda: "k")
        return vals["petrol"]

    def test_goodreturns_line(self):
        self.assertEqual(markets.parse_goodreturns(self.GOOD), 111.21)

    def test_agreeing_sources_keep_upstox_and_its_day(self):
        self.assertEqual(self.petrol(PETROL, self.GOOD), {"value": 111.21, "as_of": "2026-11-28", "source": "Upstox"})

    def test_disagreeing_sources_show_goodreturns_and_say_so(self):
        got = self.petrol(PETROL.replace("₹ 111.21 per", "₹ 113.18 per"), self.GOOD)
        self.assertEqual(got["value"], 111.21)
        self.assertEqual(got["source"], "Goodreturns; Upstox says ₹113.18")

    def test_one_source_alone_is_used(self):
        self.assertEqual(self.petrol(PETROL, None)["source"], "Upstox")


class ChangeTest(unittest.TestCase):
    def test_first_day_shows_no_change(self):
        book = markets.update({}, {"petrol": {"value": 111.21, "as_of": "2026-11-28", "source": "Upstox"}})
        self.assertEqual(book["petrol"]["prev"], None)
        self.assertEqual(markets.rows(book)[0]["change"], None)

    def test_a_new_day_moves_today_to_previous(self):
        book = {"petrol": {"value": 111.21, "as_of": "2026-11-27", "prev": None, "prev_as_of": None, "source": "Upstox"}}
        book = markets.update(book, {"petrol": {"value": 113.18, "as_of": "2026-11-28", "source": "Upstox"}})
        r = markets.rows(book)[0]
        self.assertEqual((r["value"], r["prev"], r["prev_as_of"]), (113.18, 111.21, "2026-11-27"))
        self.assertEqual((r["change"], r["change_pct"]), (1.97, 1.77))

    def test_the_same_day_updates_the_value_but_keeps_the_previous_day(self):
        book = {"nifty50": {"value": 25500, "as_of": "2026-11-28", "prev": 25884.5, "prev_as_of": "2026-11-27", "source": "Upstox"}}
        book = markets.update(book, {"nifty50": {"value": 25607.2, "as_of": "2026-11-28", "source": "Upstox"}})
        self.assertEqual((book["nifty50"]["value"], book["nifty50"]["prev"]), (25607.2, 25884.5))

    def test_a_failed_source_keeps_the_last_good_value_and_its_date(self):
        book = {"gold999": {"value": 12629.9, "as_of": "2026-11-27", "prev": 12298.2, "prev_as_of": "2026-11-26", "source": "IBJA"}}
        self.assertEqual(markets.update(book, {}), book)

    def test_a_scraped_price_far_from_the_last_good_one_is_ignored(self):
        book = {"diesel": {"value": 97.83, "as_of": "2026-11-27", "prev": None, "prev_as_of": None, "source": "Upstox"}}
        self.assertEqual(markets.update(book, {"diesel": {"value": 9.783, "as_of": "2026-11-28", "source": "Upstox"}}), book)


class WorldTest(unittest.TestCase):
    def test_daily_closes_lined_up_on_one_list_of_days(self):
        bars = {"NSE_INDEX|Nifty 50": [("2026-11-26", 100.0), ("2026-11-27", 101.25)],
                "GLOBAL_INDEX|^GSPC": [("2026-11-25", 50.0), ("2026-11-27", 51.0)]}
        calls = []

        def candles(key, unit, interval, start, end):
            calls.append((unit, interval, start, end))
            if key not in bars:
                raise RuntimeError("no data")
            return [{"ts": d + "T00:00:00+05:30", "close": c} for d, c in bars[key]]

        out = markets.world(date(2026, 11, 28), candles=candles, indices={"Nifty 50": "NSE_INDEX|Nifty 50", "S&P 500": "GLOBAL_INDEX|^GSPC", "Gone": "GLOBAL_INDEX|X"})
        self.assertEqual(out["days"], ["2026-11-25", "2026-11-26", "2026-11-27"])
        self.assertEqual(out["series"], {"Nifty 50": [None, 100.0, 101.25], "S&P 500": [50.0, None, 51.0]})
        self.assertEqual(out["failed"], ["Gone"])  # one index failing leaves the others
        self.assertEqual(calls[0], ("days", 1, date(2021, 11, 28), date(2026, 11, 28)))  # five years of daily closes


def yahoo(closes, tz="America/New_York"):
    """A Yahoo chart reply: closes {YYYY-MM-DD: close or None}, each stamped at 15:00 UTC of its day."""
    from datetime import datetime, timezone
    days = sorted(closes)
    ts = [int(datetime.fromisoformat(d).replace(hour=15, tzinfo=timezone.utc).timestamp()) for d in days]
    return json.dumps({"chart": {"result": [{"meta": {"exchangeTimezoneName": tz}, "timestamp": ts,
                                              "indicators": {"quote": [{"close": [closes[d] for d in days]}]}}]}}).encode()


class CloseToHomeTest(unittest.TestCase):
    """The Markets tab's "Close to home" chart: gold, silver, USD/INR and Accenture, five years of daily closes."""
    REPLIES = {"GC%3DF": {"2026-11-26": 2600.0, "2026-11-27": 2650.0}, "SI%3DF": {"2026-11-26": 30.0, "2026-11-27": None},
               "INR%3DX": {"2026-11-26": 89.0, "2026-11-27": 90.0}, "ACN": {"2026-11-27": 251.3}}

    def fetch(self, method, url, **kw):
        self.urls.append(url)
        sym = url.split("/chart/")[1].split("?")[0]
        if sym not in self.REPLIES:
            raise RuntimeError("Yahoo said 500")
        return yahoo(self.REPLIES[sym])

    def setUp(self):
        self.urls = []

    def test_gold_and_silver_in_rupees_lined_up_with_today_ibja_rate(self):
        book = {"gold999": {"value": 12630.0}, "silver999": {"value": 154300.0}}
        out = markets.close_to_home(book, fetch=self.fetch)
        self.assertTrue(all("range=5y&interval=1d" in u for u in self.urls))
        self.assertEqual(out["days"], ["2026-11-26", "2026-11-27"])
        gold = out["series"]["Gold 999"]
        self.assertEqual(gold[-1], 12630.0)  # the last point is today's IBJA rate
        # 26 Nov: 2600 $/oz at ₹89 = ₹7,440/g world price; scaled by the same factor as 27 Nov
        k = 12630.0 / (2650.0 * 90.0 / 31.1035)
        self.assertAlmostEqual(gold[0], round(2600.0 * 89.0 / 31.1035 * k, 2))
        self.assertEqual(out["series"]["Silver 999"], [154300.0, None])  # no close on 27 Nov: the last one is scaled
        self.assertEqual(out["series"]["USD/INR"], [89.0, 90.0])
        self.assertEqual(out["series"]["Accenture"], [None, 251.3])
        self.assertEqual(out["failed"], [])

    def test_without_an_ibja_rate_gold_is_the_world_price_in_rupees(self):
        out = markets.close_to_home({}, fetch=self.fetch)
        self.assertEqual(out["series"]["Gold 999"][-1], round(2650.0 * 90.0 / 31.1035, 2))

    def test_a_failed_series_keeps_its_last_good_copy(self):
        self.REPLIES = {**self.REPLIES}
        del self.REPLIES["ACN"]
        previous = {"days": ["2026-11-25"], "series": {"Accenture": [249.0]}}
        out = markets.close_to_home({}, fetch=self.fetch, previous=previous)
        self.assertEqual(out["failed"], ["Accenture"])
        self.assertEqual(out["days"], ["2026-11-25", "2026-11-26", "2026-11-27"])
        self.assertEqual(out["series"]["Accenture"], [249.0, None, None])

    def test_without_usd_inr_gold_and_silver_cannot_be_converted(self):
        self.REPLIES = {k: v for k, v in self.REPLIES.items() if k != "INR%3DX"}
        out = markets.close_to_home({}, fetch=self.fetch)
        self.assertEqual(sorted(out["failed"]), ["Gold 999", "Silver 999", "USD/INR"])


if __name__ == "__main__":
    unittest.main()

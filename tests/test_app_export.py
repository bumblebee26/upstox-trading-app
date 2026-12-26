"""appdata/export.py and appdata/sql.py: the app's data file, built after each lakehouse run."""
import gzip
import json
import re
import tempfile
import unittest
from unittest import mock
from datetime import date
from pathlib import Path

from appdata import export, sql
from core import storage


class SqlRowsTest(unittest.TestCase):
    def test_booleans_become_booleans(self):
        # 15 Dec: "false" stayed text, so the app counted every trade as a win and swing skipped every stock as near_low
        reply = {"manifest": {"schema": {"columns": [{"name": "won", "type_name": "BOOLEAN"}]}},
                 "result": {"data_array": [["true"], ["false"], [None]]}}
        self.assertEqual(sql.to_rows(reply), [{"won": True}, {"won": False}, {"won": None}])

    def test_numbers_become_numbers_and_the_rest_stays_text(self):
        reply = {"manifest": {"schema": {"columns": [{"name": "day", "type_name": "DATE"}, {"name": "net", "type_name": "DOUBLE"},
                                                     {"name": "n", "type_name": "LONG"}]}},
                 "result": {"data_array": [["2026-11-27", "640.5", "3"], ["2026-11-26", None, "0"]]}}
        self.assertEqual(sql.to_rows(reply), [{"day": "2026-11-27", "net": 640.5, "n": 3}, {"day": "2026-11-26", "net": None, "n": 0}])

    def test_a_statement_with_no_result_table_gives_no_rows(self):  # CREATE, DELETE and INSERT (appdata/forecast.py)
        self.assertEqual(sql.to_rows({"manifest": {"schema": {"column_count": 0}}, "result": {}}), [])
        self.assertEqual(sql.to_rows({"status": {"state": "SUCCEEDED"}}), [])


class QueriesTest(unittest.TestCase):
    def test_a_failed_query_keeps_its_previous_rows(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "good.sql").write_text("SELECT 1")
        (folder / "bad.sql").write_text("SELECT broken")

        def query(text):
            if "broken" in text:
                raise RuntimeError("table not found")
            return [{"x": 1}]

        previous = {"datasets": {"bad": {"rows": [{"x": 0}]}}}
        datasets, failed = export.run_queries(previous, query=query, folder=folder)
        self.assertEqual(datasets, {"good": {"rows": [{"x": 1}]}, "bad": {"rows": [{"x": 0}]}})
        self.assertEqual(failed, ["bad"])

    def test_every_query_file_reads_only_upx_tables(self):
        for f in sorted(export.QUERIES.glob("*.sql")):
            code = re.sub(r"--[^\n]*", "", f.read_text())  # comments are prose, not tables
            ctes = set(re.findall(r"(?i)\b(\w+)\s+AS\s*\(", code))  # WITH name AS (...): the query's own steps
            for table in re.findall(r"(?i)\b(?:from|join)\s+([\w.`]+)", code):
                self.assertTrue(table.strip("`").startswith("upx.") or table in ctes, f"{f.name}: {table}")


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.app = storage.Local(tempfile.mkdtemp())
        rows = [{"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": "SBIN", "instrument_key": "NSE_EQ|INE062A01020",
                 "isin": "INE062A01020", "name": "STATE BANK OF INDIA"},
                {"segment": "NSE_FO", "instrument_type": "FUT", "underlying_symbol": "SBIN", "lot_size": 750, "expiry": 1}]
        self.gz = gzip.compress(json.dumps(rows).encode())

    def fetch(self, method, url, **kw):
        if url.endswith(".json.gz"):
            return self.gz
        if "IndexConstituent" in url:
            return b"Company Name,Industry,Symbol,Series,ISIN Code\nState Bank of India,Financial Services,SBIN,EQ,INE062A01020\n"
        raise OSError("offline")

    world = {"days": [], "series": {}, "failed": []}

    def query(self, text):
        if "gold.watchlist" in text:  # the brief's watchlist: an ETF and a Nifty 500 stock
            return [{"day": "2026-11-27", "symbol": "LIQUIDADD", "score": 3.1, "reason": "at its 52-week high"},
                    {"day": "2026-11-27", "symbol": "SBIN", "score": 2.0, "reason": "volume 3.0× its 20-day average"}]
        if "silver.filings" in text and "INTERVAL 10" in text:  # the pools' 10 days of filings
            return [{"symbol": "SBIN", "filed_at": "2026-11-27T18:02:00+05:30", "what": "Outcome of board meeting",
                     "detail": "Q2 profit up 12%"}, {"symbol": "LIQUIDADD", "filed_at": "2026-11-27T10:00:00+05:30",
                                                     "what": "NAV", "detail": ""}]
        if "silver.board_meetings" in text:
            return [{"symbol": "SBIN", "day": "2026-12-02", "purpose": "Financial Results"}]
        if "gold.deals_board" in text:
            return [{"day": "2026-11-27", "kind": "bulk", "symbol": "SBIN", "client": "A FUND", "side": "BUY",
                     "qty": 100000, "price": 800.0, "value_cr": 8.0}]
        return [{"ok": 1}]

    def home(self, book, previous=None):
        self.home_args = (book, previous)
        return {"days": ["2026-11-27"], "series": {"USD/INR": [90.0]}, "failed": ["Accenture"]}

    def holidays(self):
        return [{"date": "2026-12-25", "description": "Christmas", "holiday_type": "TRADING_HOLIDAY", "closed_exchanges": ["NSE", "BSE"]},
                {"date": "2026-11-08", "description": "Muhurat", "holiday_type": "SPECIAL_TIMING", "closed_exchanges": []},
                {"date": "2026-12-26", "description": "MCX only", "holiday_type": "TRADING_HOLIDAY", "closed_exchanges": ["MCX"]}]

    def test_the_holiday_list_and_its_last_good_copy(self):
        self.run_once(date(2026, 11, 28))
        want = [{"day": "2026-12-25", "name": "Christmas"}]
        self.assertEqual(storage.get_json("app/data/desk.json", store=self.app)["holidays"], want)

        def down():
            raise OSError("Upstox is down")
        self.holidays = down
        self.assertIn("holidays", self.run_once(date(2026, 11, 28))["failed"])
        self.assertEqual(storage.get_json("app/data/desk.json", store=self.app)["holidays"], want)

    def run_once(self, day):
        return export.build(day, self.app, query=self.query, fetch=self.fetch, trader=self.app,
                            candles=lambda s, d: [], world=lambda day: self.world, home=self.home, holidays=self.holidays,
                            market_values=lambda: ({"petrol": {"value": 111.21, "as_of": day.isoformat(), "source": "Upstox"}}, ["cng"]))

    def test_writes_the_data_file_the_stock_list_and_the_market_book(self):
        out = self.run_once(date(2026, 11, 28))
        desk = storage.get_json("app/data/desk.json", store=self.app)
        self.assertEqual(desk["markets"][0]["item"], "petrol")
        self.assertIn("data_freshness", desk["datasets"])
        self.assertEqual(desk["failed"], ["markets: cng", "close to home: Accenture"])
        self.assertEqual(desk["home"], {"days": ["2026-11-27"], "series": {"USD/INR": [90.0]}})
        self.assertEqual(desk["feed_today"], [])  # today's Telegram messages (none here), so the 08:50 brief shows at once
        self.assertEqual(self.home_args[0]["petrol"]["value"], 111.21)  # today's book, for the IBJA rates
        self.assertIn("Stop:", desk["rules"]["E02-X1"]["rule"])  # the Shadows page's rules (shadows/rules.py)
        self.assertEqual(out["failed"], desk["failed"])
        listed = storage.get_json("app/data/stocks.json", store=self.app)
        self.assertEqual(listed["stocks"][0]["s"], "SBIN")
        self.assertEqual(listed["stocks"][0]["lot"], 750)
        self.assertEqual(listed["indices"]["Nifty 50"], ["SBIN"])
        self.assertIsNotNone(storage.get_json("history/markets/2026-11-28.json", store=self.app))

    def test_the_big_lists_get_their_own_files_and_a_failed_one_keeps_its_last(self):
        self.run_once(date(2026, 11, 27))
        desk = storage.get_json("app/data/desk.json", store=self.app)
        self.assertFalse(set(export.LATER) & set(desk["datasets"]))
        self.assertEqual(storage.get_json("app/data/deals.json", store=self.app)["rows"][0]["client"], "A FUND")
        good = self.query

        def query(text):
            if "gold.deals_board" in text:
                raise RuntimeError("warehouse hiccup")
            return good(text)
        self.query = query
        self.assertIn("deals", self.run_once(date(2026, 11, 28))["failed"])
        self.assertEqual(storage.get_json("app/data/deals.json", store=self.app)["rows"][0]["client"], "A FUND")

    def test_one_alert_when_the_main_file_grows_past_the_limit(self):
        with mock.patch.object(export, "WARN_BYTES", 10), mock.patch.object(export.telegram, "notify") as tell:
            self.run_once(date(2026, 11, 27))
            self.run_once(date(2026, 11, 28))  # still over: told once, not five times a day
        self.assertEqual(tell.call_count, 1)

    def test_the_brief_watchlist_keeps_nifty_500_members_for_the_morning(self):
        self.run_once(date(2026, 11, 28))
        saved = storage.get_json("brief/watchlist.json", store=self.app)  # the state bucket (trader) here
        self.assertEqual(saved["day"], "2026-11-27")
        self.assertEqual([r["symbol"] for r in saved["rows"]], ["SBIN"])

    def test_a_stopped_day_runs_no_sql_and_keeps_the_last_data(self):
        from lakehouse import guard
        self.run_once(date(2026, 11, 27))
        before = storage.get_json("app/data/desk.json", store=self.app) or storage.get_json(export.DESK, store=self.app)
        guard.failed(self.app, "2026-11-28", "RESOURCE_EXHAUSTED: Cannot create the resource")
        asked = []
        real = self.query
        self.query = lambda text, **kw: (asked.append(text), real(text, **kw))[1]
        self.run_once(date(2026, 11, 28))
        self.assertEqual(asked, [])  # not one SQL statement
        after = storage.get_json(export.DESK, store=self.app)
        self.assertEqual(after["datasets"], before["datasets"])  # the last good rows stay
        self.assertEqual(storage.get_json("brief/pools.json", store=self.app)["exported_on"], "2026-11-27")  # not re-dated

    def test_the_same_query_failure_twice_stops_the_rest(self):
        asked = []

        def broken(text, **kw):
            asked.append(text)
            raise RuntimeError("statement FAILED: The request could not be processed by the warehouse")
        export.run_queries(None, query=broken, store=self.app, day="2026-11-28")
        self.assertEqual(len(asked), 2)

    def test_the_pools_get_gold_data_for_nifty_500_members(self):
        self.run_once(date(2026, 11, 28))
        saved = storage.get_json("brief/pools.json", store=self.app)  # the state bucket (trader) here
        self.assertEqual((saved["exported_on"], saved["data_day"]), ("2026-11-28", "2026-11-27"))
        self.assertEqual([r["symbol"] for r in saved["watchlist"]], ["SBIN"])
        self.assertEqual([r["symbol"] for r in saved["filings"]], ["SBIN"])
        self.assertEqual(saved["meetings"][0]["purpose"], "Financial Results")
        self.assertEqual(saved["deals"][0]["client"], "A FUND")

    def test_todays_telegram_messages_are_in_the_data_file(self):
        storage.put_json("feed/2026-11-28/084102-7.json", {"ts": "2026-11-28T08:41:02+05:30", "id": 7, "text": "🌅 brief"},
                         store=self.app)
        self.run_once(date(2026, 11, 28))
        desk = storage.get_json("app/data/desk.json", store=self.app)
        self.assertEqual([(r["message_id"], r["sent_at"]) for r in desk["feed_today"]], [(7, "2026-11-28T08:41:02+05:30")])

    def test_world_chart_kept_from_the_last_run_when_every_index_fails(self):
        self.world = {"days": ["2026-11-27"], "series": {"Nifty 50": [101.0]}, "failed": []}
        self.run_once(date(2026, 11, 27))
        self.world = {"days": [], "series": {}, "failed": ["Nifty 50"]}
        self.run_once(date(2026, 11, 28))
        desk = storage.get_json("app/data/desk.json", store=self.app)
        self.assertEqual(desk["world"]["series"], {"Nifty 50": [101.0]})
        self.assertIn("world: Nifty 50", desk["failed"])

    def test_the_stock_list_is_rebuilt_once_a_day(self):
        self.run_once(date(2026, 11, 28))
        self.gz = None  # a second download would fail
        self.run_once(date(2026, 11, 28))
        self.assertEqual(storage.get_json("app/data/stocks.json", store=self.app)["day"], "2026-11-28")


if __name__ == "__main__":
    unittest.main()


class PageContractTest(unittest.TestCase):
    def test_every_dataset_the_page_reads_has_a_query(self):
        page = (Path(__file__).parent.parent / "app" / "index.html").read_text()
        used = set(re.findall(r'\bds\("(\w+)"\)', page))
        have = {f.stem for f in export.QUERIES.glob("*.sql")}
        self.assertTrue(used, "the page reads no datasets?")
        self.assertEqual(used - have, set(), "the page reads datasets that no query makes")

    def test_every_market_item_the_page_shows_is_fetched(self):
        from appdata import markets
        page = (Path(__file__).parent.parent / "app" / "index.html").read_text()
        shown = set(re.findall(r'\b(?:market|t|m)\("(\w+)"', page))
        self.assertEqual(shown - set(markets.LABELS), set())

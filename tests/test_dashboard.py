"""appdata/dashboard.py: the Databricks dashboard mirrors the app from the same query files (B1c)."""
import json
import re
import unittest
from pathlib import Path

from appdata import dashboard
from shadows import rules

ROOT = Path(__file__).resolve().parent.parent
# Each query's columns, as the warehouse returned them on 2 Dec (scripts run against the real tables).
COLUMNS = {
    "by_setup": "pool setup trades win_pct net_rs first_day last_day",
    "council": "review_id ai_yes_pct council_yes_pct net_rs",
    "data_freshness": "source newest_day",
    "deals": "day kind symbol client side qty price value_cr",
    "decisions": "trade_date pool event at_ist written_at symbol side setup qty price net_rs reason review_id ai_yes_pct "
                 "council_yes_pct entry stop target rr decided_at decided_price fill_basis why top final candidates",
    "eq_day": "day symbol close prev_close change_pct volume turnover_cr deliv_pct hi52 lo52",
    "feed": "sent_at message_id text reply_to",
    "filings": "symbol filed_at what detail link",
    "forecast_check": "pool point ord n dir_pct band_pct width_pct miss_pct naive_pct beat_pct disagreed forecast_right ai_right",
    "forecast_trades": "made_on pool source symbol side start_price forecast lower upper actual in_band err_pct dir_right",
    "pool_days": "day pool balance value starting_capital realized_today open_positions",
    "review_log": "day time symbol side setup council_yes_pct ai_yes_pct break_even_pct take_from_pct rr cost_r decision "
                  "skip_why net_rs result result_r",
    "shadow_board": "day variant family trades net_rs avg_trade_rs luck_line status",
    "shadow_intraday": "day variant net_rs trades",
    "shadow_rules": "shadow family name rule",
    "shadow_values": "day shadow kind capital value gain_rs gain_pct holdings closed_trades",
    "timeline": "trade_date pool symbol review_id net_rs facts_s ai_decide_s council_s approval approval_s placing_s fill_s "
                "fill_cost_r hold_min total_min",
    "trades": "trade_date pool symbol qty exit_price net_rs charges_rs exit_reason review_id setup rating won",
    "trading_daily": "day pool trades wins net_rs charges_rs balance",
    "your_calls": "pool rating trades won net_rs call_right_pct",
    "watchlist": "day symbol close move_pct volume_x trend near_high near_low avg_20d avg_50d avg_200d high_52w low_52w "
                 "avg_turnover_cr score reason",
}


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.d = dashboard.build()
        self.names = {ds["name"] for ds in self.d["datasets"]}

    def widgets(self):
        for page in self.d["pages"]:
            for item in page["layout"]:
                yield page, item

    def test_every_dataset_the_app_reads_is_in_the_dashboard(self):
        app = set(re.findall(r'ds\("([a-z_]+)"\)', (ROOT / "app" / "index.html").read_text()))
        self.assertEqual(app - self.names, set())
        self.assertEqual(self.names, {p.stem for p in (ROOT / "appdata" / "queries").glob("*.sql")} | {"shadow_rules"})

    def test_the_datasets_are_the_query_files_word_for_word(self):
        for ds in self.d["datasets"]:
            if ds["name"] == "shadow_rules":  # built from docs/STRATEGIES.md, not a query file
                continue
            text = (ROOT / "appdata" / "queries" / f"{ds['name']}.sql").read_text()
            self.assertEqual("".join(ds["queryLines"]), text)
            self.assertTrue(all(line.endswith("\n") for line in ds["queryLines"]))  # lines are joined as they are

    def test_widgets_use_real_columns_and_matching_names(self):
        for page, item in self.widgets():
            w = item["widget"]
            for q in w.get("queries") or []:
                ds = q["query"]["datasetName"]
                self.assertIn(ds, self.names, w["name"])
                cols = (COLUMNS.get(ds) or "").split()
                for f in q["query"]["fields"]:
                    for col in re.findall(r"`([a-z_0-9]+)`", f["expression"]):
                        if cols:
                            self.assertIn(col, cols, f"{w['name']}: {col} is not a column of {ds}")
            spec = w.get("spec") or {}
            if spec.get("widgetType", "").startswith("filter"):
                continue
            used = {f["name"] for q in w.get("queries") or [] for f in q["query"]["fields"]}
            enc = json.dumps(spec.get("encodings", {}))
            for name in re.findall(r'"fieldName": "([^"]+)"', enc):
                self.assertIn(name, used, f"{w['name']}: {name} has no query field")

    def test_rows_fill_the_12_column_grid_and_names_are_safe(self):
        for page in self.d["pages"]:
            self.assertEqual((page["pageType"], page["layoutVersion"]), ("PAGE_TYPE_CANVAS", "GRID_V1"))
            rows = {}
            for item in page["layout"]:
                p = item["position"]
                rows.setdefault(p["y"], 0)
                rows[p["y"]] += p["width"]
                self.assertRegex(item["widget"]["name"], r"^[A-Za-z0-9_-]{1,60}$")
            self.assertTrue(all(w == 12 for w in rows.values()), f"{page['name']}: {rows}")

    def test_the_pool_pages_open_on_their_own_pool(self):
        for page, pool in (("intraday", "intraday"), ("swing", "swing"), ("long_term", "long_term")):
            p = next(x for x in self.d["pages"] if x["name"] == page)
            f = next(i["widget"] for i in p["layout"] if i["widget"].get("spec", {}).get("widgetType") == "filter-single-select")
            self.assertEqual(f["spec"]["selection"]["defaultSelection"]["values"]["values"], [{"value": pool}])

    def test_the_rules_dataset_lists_every_shadow_with_its_rule(self):
        ds = next(d for d in self.d["datasets"] if d["name"] == "shadow_rules")
        text = "".join(ds["queryLines"])
        self.assertTrue(all(line.endswith("\n") for line in ds["queryLines"]))
        for name in rules.all_rules():
            self.assertIn(f"('{name}', ", text)
        self.assertIn("India VIX\\'s previous close", text)  # quotes are escaped for Databricks SQL
        self.assertTrue(text.rstrip().endswith("AS t(shadow, family, name, rule)"))
        p = next(x for x in self.d["pages"] if x["name"] == "shadows")
        self.assertIn("shadows-rules", [i["widget"]["name"] for i in p["layout"]])

    def test_the_committed_file_is_up_to_date(self):  # run: python -m appdata.dashboard
        self.assertEqual(json.loads(dashboard.FILE.read_text()), self.d)


if __name__ == "__main__":
    unittest.main()

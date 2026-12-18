"""The Databricks dashboard (B1c): the same data as the phone app, from the same query files.

  python -m appdata.dashboard      writes infra/databricks/dashboard.lvdash.json (Terraform deploys it)

Every dataset is one file in appdata/queries/, word for word, so the app and the dashboard can never disagree;
tests/test_dashboard.py checks the app reads nothing the dashboard lacks and the committed file is current.
Pages: Desk, Intraday, Swing, Long-term (each opens on its own pool), Shadows, Markets, Feed, Scorecard. Read-only;
it queries the warehouse only when opened.
"""
import json
from pathlib import Path

from shadows import rules

ROOT = Path(__file__).resolve().parent.parent
QUERIES = ROOT / "appdata" / "queries"
FILE = ROOT / "infra" / "databricks" / "dashboard.lvdash.json"
RS = {"type": "number-currency", "currencyCode": "INR", "abbreviation": "compact",
      "decimalPlaces": {"type": "max", "places": 2}}
POOLS = (("intraday", "Intraday"), ("swing", "Swing"), ("long_term", "Long-term"))
POOL_DATASETS = ("trading_daily", "trades", "decisions", "by_setup", "forecast_trades")


def _datasets():
    return [{"name": p.stem, "displayName": p.stem.replace("_", " ").capitalize(),
             "queryLines": [line + "\n" for line in p.read_text().split("\n")[:-1]]}
            for p in sorted(QUERIES.glob("*.sql"))] + [_rules_dataset()]


def _rules_dataset():
    """Each shadow's rule as written in docs/STRATEGIES.md (shadows/rules.py), as a fixed list of rows."""
    def q(text):
        return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"
    rows = sorted(rules.all_rules().items())
    lines = ["-- Each shadow's rule, from docs/STRATEGIES.md (shadows/rules.py); rebuilt with python -m appdata.dashboard.\n",
             "SELECT * FROM VALUES\n"]
    lines += [f"  ({q(k)}, {q(r['family'])}, {q(r['name'])}, {q(r['rule'])}){',' if i < len(rows) - 1 else ''}\n"
              for i, (k, r) in enumerate(rows)]
    return {"name": "shadow_rules", "displayName": "Shadow rules", "queryLines": lines + ["AS t(shadow, family, name, rule)\n"]}


def _text(name, lines, y, h=1):
    return {"widget": {"name": name, "multilineTextboxSpec": {"lines": lines}},
            "position": {"x": 0, "y": y, "width": 12, "height": h}}


def _table(name, ds, title, cols, x, y, w=12, h=6):
    """cols: [(column, label) or (column, label, "rs")]."""
    return {"widget": {"name": name,
                       "queries": [{"name": "main_query", "query": {
                           "datasetName": ds, "fields": [{"name": c[0], "expression": f"`{c[0]}`"} for c in cols],
                           "disaggregated": True}}],
                       "spec": {"version": 2, "widgetType": "table",
                                "encodings": {"columns": [dict({"fieldName": c[0], "displayName": c[1]},
                                                               **({"format": RS} if c[2:] == ("rs",) else {}))
                                                          for c in cols]},
                                "frame": {"showTitle": True, "title": title}}},
            "position": {"x": x, "y": y, "width": w, "height": h}}


def _chart(name, kind, ds, title, x_col, y_col, y_label, color, x, y, w=6, h=5):
    agg = f"sum({y_col})"
    return {"widget": {"name": name,
                       "queries": [{"name": "main_query", "query": {
                           "datasetName": ds,
                           "fields": [{"name": x_col, "expression": f"`{x_col}`"},
                                      {"name": agg, "expression": f"SUM(`{y_col}`)"}]
                           + ([{"name": color, "expression": f"`{color}`"}] if color else []),
                           "disaggregated": False}}],
                       "spec": {"version": 3, "widgetType": kind,
                                "encodings": dict({"x": {"fieldName": x_col, "scale": {"type": "temporal"},
                                                         "displayName": "Day"},
                                                   "y": {"fieldName": agg, "scale": {"type": "quantitative"},
                                                         "displayName": y_label, "format": RS}},
                                                  **({"color": {"fieldName": color, "scale": {"type": "categorical"},
                                                                "displayName": "Pool"}} if color else {})),
                                "frame": {"showTitle": True, "title": title}}},
            "position": {"x": x, "y": y, "width": w, "height": h}}


def _pool_filter(page, pool, y):
    queries = [{"name": f"{page}_{ds}", "query": {"datasetName": ds, "fields": [{"name": "pool", "expression": "`pool`"}],
                                                  "disaggregated": False}} for ds in POOL_DATASETS]
    return {"widget": {"name": f"{page}-pool",
                       "queries": queries,
                       "spec": {"version": 2, "widgetType": "filter-single-select",
                                "encodings": {"fields": [{"fieldName": "pool", "displayName": "Pool", "queryName": q["name"]}
                                                         for q in queries]},
                                "selection": {"defaultSelection": {"values": {"dataType": "STRING",
                                                                              "values": [{"value": pool}]}}},
                                "frame": {"showTitle": True, "title": "Pool"}}},
            "position": {"x": 0, "y": y, "width": 12, "height": 2}}


def _page(name, title, layout):
    return {"name": name, "displayName": title, "pageType": "PAGE_TYPE_CANVAS", "layoutVersion": "GRID_V1",
            "layout": layout}


TRADES = [("trade_date", "Day"), ("symbol", "Stock"), ("qty", "Shares"), ("exit_price", "Exit ₹"),
          ("net_rs", "Net", "rs"), ("charges_rs", "Charges", "rs"), ("exit_reason", "Why it closed"), ("setup", "Setup"),
          ("rating", "Your call")]
DECISIONS = [("trade_date", "Day"), ("at_ist", "Time (IST)"), ("event", "What"), ("symbol", "Stock"), ("side", "Side"),
             ("qty", "Shares"), ("price", "Price ₹"), ("net_rs", "Net", "rs"), ("reason", "Reason")]


def _pool_page(pool, title):
    p = pool.replace("_", "-")
    layout = [_text(f"{p}-title", [f"## {title}\n", "\n", "Paper money. Opens on this pool; the Pool box changes it.\n"], 0, 2),
              _pool_filter(p, pool, 2),
              _chart(f"{p}-daily", "bar", "trading_daily", "Net each day after charges", "day", "net_rs", "Net", None, 0, 4),
              _table(f"{p}-setups", "by_setup", "By setup", [("setup", "Setup"), ("trades", "Trades"),
                                                              ("win_pct", "Won %"), ("net_rs", "Net", "rs")], 6, 4, 6, 5),
              _table(f"{p}-trades", "trades", "Closed trades", TRADES, 0, 9, 12, 7),
              _table(f"{p}-decisions", "decisions", "Decisions", DECISIONS, 0, 16, 12, 7),
              _table(f"{p}-forecasts", "forecast_trades", "Forecast against what happened (comparison only)",
                     [("made_on", "Made"), ("source", "AI or shadow"), ("symbol", "Stock"), ("forecast", "Forecast ₹"),
                      ("actual", "Actual ₹"), ("in_band", "Inside the band"), ("err_pct", "Miss %")], 0, 23, 12, 6)]
    if pool == "intraday":
        layout.append(_table("intraday-timeline", "timeline", "Time per trade",
                             [("trade_date", "Day"), ("symbol", "Stock"), ("approval", "Approval"), ("placing_s", "Placing s"),
                              ("fill_s", "Fill s"),
                              ("hold_min", "Held min"), ("net_rs", "Net", "rs")], 0, 29, 12, 6))
    return _page(pool, title, layout)


def build():
    pages = [
        _page("desk", "Desk", [
            _text("desk-title", ["# Paper Trader\n", "\n",
                                 "Dummy money, NSE. The same data as the phone app; the app stays the main screen.\n"], 0, 2),
            _chart("desk-balance", "line", "pool_days", "Each pool's balance", "day", "balance", "Balance", "pool", 0, 2, 12),
            _chart("desk-net", "bar", "trading_daily", "Net each day after charges", "day", "net_rs", "Net", "pool", 0, 7),
            _table("desk-fresh", "data_freshness", "Newest data", [("source", "Source"), ("newest_day", "Newest day")], 6, 7, 6, 5)]),
        *[_pool_page(p, t) for p, t in POOLS],
        _page("shadows", "Shadows", [
            _text("shadows-title", ["## Shadows\n", "\n", "Rule-based paper tests; they never touch a real trade.\n"], 0, 2),
            _table("shadows-board", "shadow_board", "Intraday shadows, total",
                   [("variant", "Shadow"), ("family", "Family"), ("trades", "Trades"), ("net_rs", "Net", "rs"),
                    ("avg_trade_rs", "Per trade", "rs"), ("luck_line", "Luck line", "rs"), ("status", "Status")], 0, 2, 12, 8),
            _table("shadows-values", "shadow_values", "Swing and long-term shadows",
                   [("day", "Day"), ("shadow", "Shadow"), ("kind", "Kind"), ("value", "Value", "rs"),
                    ("gain_pct", "Gain %"), ("holdings", "Holdings")], 0, 10, 12, 7),
            _table("shadows-days", "shadow_intraday", "Intraday shadows by day",
                   [("day", "Day"), ("variant", "Shadow"), ("trades", "Trades"), ("net_rs", "Net", "rs")], 0, 17, 12, 7),
            _table("shadows-holdings", "shadow_holdings", "Swing and long-term shadows: holding now",
                   [("shadow", "Shadow"), ("day", "Day"), ("stocks", "Stocks (symbol, qty, buy, latest)")], 0, 24, 12, 8),
            _table("shadows-trades", "shadow_trades", "Intraday shadow trades, last 30 days",
                   [("day", "Day"), ("variant", "Shadow"), ("symbol", "Stock"), ("side", "Side"), ("entry_at", "In"),
                    ("exit_at", "Out"), ("exit_reason", "Exit"), ("net_rs", "Net", "rs"), ("r", "R")], 0, 32, 12, 8),
            _table("shadows-rules", "shadow_rules", "What each shadow does",
                   [("shadow", "Shadow"), ("family", "Family"), ("name", "Name"), ("rule", "Rule")], 0, 40, 12, 10)]),
        _page("markets", "Markets", [
            _table("markets-eq", "eq_day", "Stocks, last trading day",
                   [("symbol", "Stock"), ("close", "Close ₹"), ("change_pct", "Change %"), ("turnover_cr", "Turnover ₹ cr"),
                    ("deliv_pct", "Delivery %"), ("hi52", "52-week high"), ("lo52", "52-week low")], 0, 0, 12, 8),
            _table("markets-deals", "deals", "Bulk and block deals",
                   [("day", "Day"), ("kind", "Kind"), ("symbol", "Stock"), ("client", "Client"), ("side", "Side"),
                    ("value_cr", "Value ₹ cr")], 0, 8, 6, 7),
            _table("markets-filings", "filings", "Filings, last 3 days",
                   [("filed_at", "Filed (IST)"), ("symbol", "Stock"), ("what", "What"), ("detail", "Detail")], 6, 8, 6, 7),
            _table("markets-watch", "watchlist", "Stocks to watch (context, not advice)",
                   [("symbol", "Stock"), ("close", "Close ₹"), ("move_pct", "Move %"), ("volume_x", "Volume × 20-day avg"),
                    ("trend", "Trend"), ("reason", "Why")], 0, 15, 12, 8)]),
        _page("feed", "Feed", [
            _table("feed-messages", "feed", "Every Telegram message", [("sent_at", "Sent (IST)"), ("text", "Message")], 0, 0, 12, 12)]),
        _page("scorecard", "Scorecard", [
            _table("score-calls", "your_calls", "Your calls", [("pool", "Pool"), ("rating", "Your call"), ("trades", "Trades"),
                                                              ("won", "Won"), ("call_right_pct", "Right %"),
                                                              ("net_rs", "Net", "rs")], 0, 0, 6, 5),
            _table("score-reviews", "review_log", "Signals: taken or vetoed, and what happened",
                   [("day", "Day"), ("time", "Time"), ("symbol", "Stock"), ("setup", "Setup"), ("exit_rule", "Exit rule"),
                    ("decision", "Decision"), ("skip_why", "Veto fact"), ("result_r", "Result R")], 6, 0, 6, 5),
            _table("score-forecasts", "forecast_check", "Forecast check, last 30 days (comparison only)",
                   [("pool", "Pool"), ("point", "Point"), ("n", "Scored"), ("dir_pct", "Direction right %"),
                    ("band_pct", "Inside the band %"), ("width_pct", "Band width %"), ("miss_pct", "Typical miss %"),
                    ("naive_pct", '"No change" miss %'), ("beat_pct", 'Beat "no change" %'),
                    ("disagreed", "Disagreed with the AI"), ("forecast_right", "Forecast right"), ("ai_right", "AI right")],
                   0, 5, 12, 6)]),
    ]
    theme = {"canvasBackgroundColor": {"light": "#F5F5F5", "dark": "#000000"},
             "widgetBackgroundColor": {"light": "#FFFFFF", "dark": "#121212"},
             "widgetBorderColor": {"light": "#FFFFFF", "dark": "#121212"},
             "fontColor": {"light": "#111111", "dark": "#F5F5F5"},
             "selectionColor": {"light": "#15803D", "dark": "#4ADE80"},
             "visualizationColors": ["#2563EB", "#D97706", "#7C3AED", "#0891B2", "#DB2777", "#64748B", "#0D9488"],
             "widgetHeaderAlignment": "LEFT"}
    return {"datasets": _datasets(), "pages": pages, "uiSettings": {"theme": theme}}


if __name__ == "__main__":
    FILE.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {FILE.relative_to(ROOT)}")

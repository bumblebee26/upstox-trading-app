"""The MCP server the trading session's Claude uses. Claude has only these tools: no shell, files or web.

  python -m trader.server     run as an MCP server (the session workflow starts it)
"""
import logging
from datetime import datetime

try:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server
except ImportError:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server

from core import upstox
from trader import engine

log = logging.getLogger("upx")
mcp = _Server("upx-trader")
_engine = None


def _e():
    global _engine
    if _engine is None:
        _engine = engine.Engine()
    return _engine


def _safe(fn, *args, **kwargs):
    """A failing call returns its error to Claude instead of ending the session."""
    try:
        return fn(*args, **kwargs)
    except Exception as err:  # noqa: BLE001
        log.exception("tool failed")
        return {"error": f"{type(err).__name__}: {str(err)[:300]}"}


@mcp.tool()
def start_day() -> dict:
    """Start (or resume) today's intraday session: loads the paper ledger, sets today's risk per trade from
    India VIX, and returns the account plus yesterday's FII and DII cash flows. Call once, first."""
    def run():
        view = _e().start_day()
        flows = {}
        for who in ("fii", "dii"):
            try:
                flows[who] = upstox.latest_flow(upstox.flows(who, "NSE_EQ|CASH"))  # {day, buy_cr, sell_cr, net_cr}
            except Exception as err:  # noqa: BLE001 - flows are context only
                flows[who] = f"unavailable: {err}"
        return {"account": view, "flows_previous_day": flows}
    return _safe(run)


@mcp.tool()
def wait_for_open() -> dict:
    """Wait until 09:15 IST (answers Telegram meanwhile). Returns the account."""
    return _safe(lambda: _e().wait_until(_e().now().replace(hour=9, minute=15, second=0, microsecond=0)))


@mcp.tool()
def build_list() -> list:
    """Today's opening list (up to 20). Before 09:13 it waits for the pre-open auction to finish, then ranks by the
    gap, pre-open volume and overnight news; from 09:15 also by relative volume, the move from the open, the side of
    VWAP and strength against the sector index. Loss-making companies (P/E at or below 0) are dropped.
    "notes" on a row: results due today, and the last session's big deals (who bought or sold, ₹ crore).
    Call at the start, after the 09:30 candle, at 10:30 and at 12:30; then set_watchlist."""
    return _safe(_e().build_list)


@mcp.tool()
def set_watchlist(picks: dict) -> dict:
    """Choose the stocks to trade from the latest build_list: {"SYMBOL": "one-line reason (news, fundamentals,
    the open)"}, 1-20 of them. Replaces the previous watchlist."""
    return _safe(_e().set_watchlist, picks)


@mcp.tool()
def scan_setups() -> list:
    """After each 5-minute close: the core setups (opening range breakout, VWAP reclaim or loss, previous day high
    or low break, first pullback) on the watchlist's finished bar. Each signal has its stop, the exit rule code
    will run and the stock's notes (results due today, big deals). Take or veto every signal before the next close."""
    return _safe(_e().scan_setups)


@mcp.tool()
def take_signal(signal_id: str, why: str) -> dict:
    """Place a signal. The risk gate sizes it from the signal's stop (0.5% of the pool at risk) and checks every
    limit; it fills at the next 1-minute open. Code then runs the exit rule."""
    return _safe(_e().take_signal, signal_id, why)


@mcp.tool()
def veto_signal(signal_id: str, fact: str) -> dict:
    """Pass on a signal. Name the fact from get_facts or company_news that makes it a bad trade (for example
    "results at 14:00 today" or "stopped at yesterday's high twice since 10:00")."""
    return _safe(_e().veto_signal, signal_id, fact)


@mcp.tool()
def get_facts(symbol: str) -> dict:
    """The facts packet for one stock: day (VWAP, opening ranges, value area, relative volume), 5-minute,
    15-minute and daily indicators and patterns, levels, the quote (spread, circuit room), market context and
    the stock's NSE filings of the last 2 days (results, orders, board outcomes)."""
    return _safe(_e().get_facts, symbol.upper())


@mcp.tool()
def company_news(symbol: str) -> list:
    """Latest news headlines for one stock (Upstox), newest first."""
    def run():
        key = _e()._key(symbol.upper())
        items = upstox.news([key]).get(key, [])
        return [{"heading": i.get("heading"), "summary": (i.get("summary") or "")[:300],
                 "published": datetime.fromtimestamp(i["published_time"] / 1000).strftime("%d %b %H:%M")}
                for i in items[:8] if i.get("published_time")]
    return _safe(run)


@mcp.tool()
def account_status() -> dict:
    """The intraday paper account: balance, today's net P&L after charges, trades, open positions, risk %."""
    return _safe(lambda: engine.ledger_view(_e().state))


@mcp.tool()
def adjust_stop(symbol: str, new_stop: float, why: str) -> dict:
    """Tighten or trail an open position's stop (on top of its exit rule). Widening is refused by code."""
    return _safe(_e().adjust_stop, symbol.upper(), new_stop, why)


@mcp.tool()
def exit_position(symbol: str, why: str) -> dict:
    """Close an open position at the live price now (an early exit on weakness: say what you saw)."""
    return _safe(_e().exit_position, symbol.upper(), why)


@mcp.tool()
def wait_for_next_candle() -> dict:
    """Wait until 3 s after the next 5-minute candle closes. Meanwhile code runs each position's exit rule every
    minute, squares off at 15:15 and answers the owner on Telegram. Returns the account. One per cycle."""
    return _safe(_e().wait_for_next_candle)


@mcp.tool()
def end_of_day_report() -> dict:
    """At 15:15: send the day report and check that the ledger and the journal agree within ₹1. Called earlier,
    it waits until 15:15 (answering Telegram and running the exits meanwhile)."""
    return _safe(_e().report)


if __name__ == "__main__":
    mcp.run()

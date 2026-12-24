"""Each shadow's rule in plain words, read from the catalog tables in docs/STRATEGIES.md, so the app and the
dashboard show exactly what the doc (and the code built from it) says.

A table row is any "| ID | ... |" line whose ID is capital letters and digits (E04, X1, O1, S01, CH, L01, B01, A01).
Combined names are spelled out: E04-O1 is entry E04 with exit X1 and filter O1; S01-CH is S01 with exit CH.
"""
import re
from pathlib import Path

from shadows import families

DOC = Path(__file__).resolve().parent.parent / "docs" / "STRATEGIES.md"
ROW = re.compile(r"^\|\s*([A-Z][A-Z0-9]*)\s*\|(.*)\|\s*$")


def parse(text):
    """{id: [cells after the id]} for every catalog row (header rows such as "| ID | ..." are skipped)."""
    out = {}
    for line in text.splitlines():
        m = ROW.match(line.strip())
        if m and m.group(1) != "ID":
            out[m.group(1)] = [c.strip() for c in m.group(2).split("|")]
    return out


def _sentence(text, lead=""):
    text = text.rstrip(".")
    if lead and text[:1].isupper() and not text.startswith(("India", "Nifty", "VWAP", "NIFTYBEES")):
        text = text[0].lower() + text[1:]
    return f"{lead}{text}."


def describe(variant, table):
    """(name, rule) for one shadow."""
    base, _, part = variant.partition("-")
    cells = table[base]
    if base[0] == "B":  # benchmarks: B01-swing and B01-long share one row
        return cells[0], ""
    if base[0] == "A":
        return "AI entries, rule exits", _sentence(cells[0])
    if base[0] == "E":
        name, signal, stop = cells
        exit_id, overlay = (part, None) if part.startswith("X") else ({"O4": "X4"}.get(part, "X1"), part or None)  # intraday.OVERLAY_EXIT
        text = " ".join([_sentence(signal), _sentence(stop, "Stop: "), _sentence(table[exit_id][0], "Exit: ")])
        if overlay:
            text += " " + _sentence(table[overlay][0], "Only trade when ")
        return name, text
    name, rule = cells[0], cells[1]
    text = _sentence(rule)
    if part:  # swing exit variants: S01-CH, S01-SAR, S01-T10
        text += " " + _sentence(table[part][0], "Exit instead: ")
    return name, text


def all_rules(path=DOC):
    """{variant: {"name", "family", "rule"}} for every shadow that runs."""
    from shadows import daily, intraday, longterm, run, swing  # here, so parse() and describe() stay light
    table = parse(Path(path).read_text())
    names = [*intraday.VARIANTS, *run.AI_SPLITS, *swing.STRATEGIES, *longterm.STRATEGIES, *daily.BENCHMARKS]
    out = {}
    for v in names:
        name, rule = describe(v, table)
        out[v] = {"name": name, "family": families.family(v), "rule": rule}
    return out

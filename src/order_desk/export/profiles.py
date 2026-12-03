"""Export profiles: the column layout of one system's own CSV import.

A profile is a data file -- headers in order, and which of an order's fields
fills each -- so adding a system is adding a file, once its layout has been
confirmed from the vendor's own documentation (each profile cites it). Only
layouts that were confirmed are shipped.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

PROFILE_DIR = Path(__file__).parent / "profiles"
# a cell starting with one of these is run as a formula by a spreadsheet
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def load_profiles() -> dict[str, dict]:
    return {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(PROFILE_DIR.glob("*.json"))
    }


def _safe(value) -> str:
    """Text that a spreadsheet will show, not execute: an order's fields are
    whatever a customer wrote."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_STARTS) else text


def _cell(field: str, order: dict, line: dict):
    if field == "blank":
        return ""
    if field == "unit_price":
        return f"{line['unit_price_cents'] / 100:.2f}"
    if field == "quantity":
        return line["quantity"]  # a number, kept a number
    return _safe(line[field] if field in line else order.get(field))


def render_csv(profile: dict, orders: list[dict]) -> str:
    """One row per order line, the order's own fields repeated on each."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow([column["header"] for column in profile["columns"]])
    for order in orders:
        for line in order["lines"]:
            writer.writerow([_cell(column["field"], order, line) for column in profile["columns"]])
    return out.getvalue()

"""The answer key: orders as the customer's staff keyed them into the ERP.

Read from the ERP's own export (one row per order line). Columns are found by
what their headers mean, with an explicit mapping to override. The export is
what the clerk entered, not what the customer wrote: a change agreed by phone
shows up as a difference, and the report says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

HEADERS = {
    "ref": ("order no", "order number", "order ref", "order id", "sales order", "so number",
            "so no", "invoice no", "invoice number", "订单号", "訂單號", "单号", "單號"),
    "po": ("customer po", "po", "po number", "po no", "customer reference", "reference",
           "客户订单号", "客戶訂單號"),
    "customer": ("customer", "customer name", "customer code", "card id", "company",
                 "客户", "客戶", "客户名称", "客戶名稱"),
    "date": ("order date", "date", "invoice date", "日期", "订单日期", "訂單日期"),
    "sku": ("item code", "sku", "item no", "item number", "product code", "code", "stock code",
            "产品编号", "產品編號", "货号", "貨號"),
    "quantity": ("qty", "quantity", "units", "order qty", "数量", "數量"),
}  # fmt: skip
REQUIRED = {
    "ref": "order reference",
    "customer": "customer",
    "date": "order date",
    "sku": "item code",
    "quantity": "quantity",
}
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%y", "%d %b %Y")


@dataclass(frozen=True)
class TruthLine:
    sku: str
    quantity: int


@dataclass(frozen=True)
class TruthOrder:
    ref: str
    po: str | None
    customer: str
    date: date
    lines: tuple[TruthLine, ...]


def _columns(header: list[str], mapping: dict[str, str]) -> dict[str, int]:
    cells = [cell.strip().lower() for cell in header]
    found = {}
    for field, synonyms in HEADERS.items():
        names = [mapping[field].strip().lower()] if field in mapping else synonyms
        index = next((cells.index(name) for name in names if name in cells), None)
        if index is not None:
            found[field] = index
    return found


def _date(text: str, label: str) -> date:
    text = text.strip().split(" ")[0] if ":" in text else text.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"{label} is not a date: {text}")


def _quantity(text: str, label: str) -> int:
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        raise ValueError(f"{label} is not a whole number: {text}") from None
    if number != int(number):
        raise ValueError(f"{label} is not a whole number: {text}")
    return int(number)


def read_truth(
    rows: list[list[str]], mapping: dict[str, str] | None = None
) -> tuple[list[TruthOrder], list[dict]]:
    """Orders from the export's rows, and the rows that could not be used."""
    if not rows:
        return [], [{"row": 1, "reason": "the file is empty"}]
    header = rows[0]
    columns = _columns(header, mapping or {})
    for field, what in REQUIRED.items():
        if field not in columns:
            headers = ", ".join(header)
            return [], [{"row": 1, "reason": f"no column for the {what} (headers: {headers})"}]
    label = {field: header[index] for field, index in columns.items()}

    def cell(row: list[str], field: str) -> str:
        index = columns.get(field)
        return row[index].strip() if index is not None and index < len(row) else ""

    heads: dict[str, tuple] = {}
    lines: dict[str, list[TruthLine]] = {}
    rejected = []
    broken: set[str] = set()
    for number, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        ref = cell(row, "ref")
        try:
            if not ref:
                raise ValueError("no order reference")
            if not cell(row, "sku"):
                raise ValueError("no item code")
            when = _date(cell(row, "date"), label["date"])
            line = TruthLine(cell(row, "sku"), _quantity(cell(row, "quantity"), label["quantity"]))
        except ValueError as exc:
            # half an order is a wrong answer key: the whole order is left out
            left_out = f" (order {ref} left out)" if ref else ""
            rejected.append({"row": number, "reason": f"{exc}{left_out}"})
            broken.add(ref)
            continue
        heads.setdefault(ref, (cell(row, "po") or None, cell(row, "customer"), when))
        lines.setdefault(ref, []).append(line)
    orders = [TruthOrder(ref, *heads[ref], tuple(lines[ref])) for ref in heads if ref not in broken]
    return orders, rejected

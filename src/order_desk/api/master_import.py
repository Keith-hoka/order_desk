"""Read an org's products or customers out of a spreadsheet or CSV.

A customer's export never has our column names, so each field is found by
what its header means (English and Chinese synonyms), with an explicit
mapping to override. A row that cannot be used is reported with its reason
and its row number in the file, never dropped silently.
"""

from __future__ import annotations

import re

from order_desk.api.master import MasterCustomer, MasterProduct, MasterStore
from order_desk.catalog import normalize
from order_desk.ingest.attachments import CSV, XLSX, Attachment, sniff, table_rows

PRODUCT_HEADERS = {
    "sku": ("sku", "item code", "item no", "item number", "code", "product code", "part no",
            "part number", "stock code", "产品编号", "產品編號", "编号", "編號", "货号", "貨號",
            "料号", "料號"),
    "name": ("name", "description", "product", "product name", "item name", "item", "品名",
             "产品名称", "產品名稱", "名称", "名稱", "描述"),
    "unit": ("unit", "uom", "unit of measure", "units", "单位", "單位"),
    "moq": ("moq", "min qty", "minimum", "min order", "minimum order", "最小起订量", "最小訂量"),
    "max_qty": ("max qty", "maximum", "max order", "最大订量", "最大訂量"),
    "price": ("price", "unit price", "sell price", "selling price", "单价", "單價", "价格", "價格"),
}  # fmt: skip
CUSTOMER_HEADERS = {
    "code": ("code", "customer code", "customer id", "customer no", "account", "card id",
             "客户编号", "客戶編號", "编号", "編號"),
    "name": ("name", "company", "company name", "customer", "customer name", "客户名称",
             "客戶名稱", "公司", "名称", "名稱"),
    "emails": ("email", "emails", "email address", "contact email", "邮箱", "電郵", "邮件"),
    "domains": ("domain", "domains", "email domain", "域名", "網域"),
}  # fmt: skip
PURCHASE_HEADERS = {
    "customer": ("customer", "customer name", "customer code", "card id", "company",
                 "客户", "客戶", "客户名称", "客戶名稱"),
    "sku": ("item code", "sku", "item no", "item number", "product code", "code", "stock code",
            "产品编号", "產品編號", "货号", "貨號"),
}  # fmt: skip


def table_of(filename: str, data: bytes) -> list[list[str]]:
    """The file's rows; ValueError when it is not a spreadsheet or CSV."""
    media_type = sniff(data, filename if filename.lower().endswith(".csv") else filename + ".csv")
    if media_type not in (XLSX, CSV):
        raise ValueError("upload a .xlsx or .csv file")
    return table_rows(Attachment(filename, media_type, data, inline=False))


def _columns(header: list[str], wanted: dict, mapping: dict[str, str]) -> dict[str, int]:
    """Field -> column index: an explicit mapping first, then by synonym."""
    cells = [cell.strip().lower() for cell in header]
    found = {}
    for field, synonyms in wanted.items():
        names = [mapping[field].strip().lower()] if field in mapping else synonyms
        index = next((cells.index(name) for name in names if name in cells), None)
        if index is not None:
            found[field] = index
    return found


def _cell(row: list[str], columns: dict[str, int], field: str) -> str:
    index = columns.get(field)
    return row[index].strip() if index is not None and index < len(row) else ""


def _whole(text: str, label: str) -> int | None:
    if not text:
        return None
    if not re.fullmatch(r"\d+(\.0+)?", text):
        raise ValueError(f"{label} is not a whole number: {text}")
    return int(float(text))


def _cents(text: str, label: str) -> int | None:
    cleaned = re.sub(r"[,$¥￥\s]|[A-Za-z]", "", text)
    if not cleaned:
        return None
    if not re.fullmatch(r"\d+(\.\d+)?", cleaned):
        raise ValueError(f"{label} is not a price: {text}")
    return round(float(cleaned) * 100)


def _missing_column(header: list[str], what: str) -> list[dict]:
    return [{"row": 1, "reason": f"no column for the {what} (headers: {', '.join(header)})"}]


def parse_products(
    rows: list[list[str]], mapping: dict[str, str] | None = None
) -> tuple[list[MasterProduct], list[dict]]:
    """Products and the rows rejected, each as {row, reason}."""
    if not rows:
        return [], [{"row": 1, "reason": "the file is empty"}]
    header = rows[0]
    columns = _columns(header, PRODUCT_HEADERS, mapping or {})
    for field, what in (("sku", "product code"), ("name", "product name")):
        if field not in columns:
            return [], _missing_column(header, what)
    label = {field: header[index] for field, index in columns.items()}
    products, rejected = [], []
    seen: set[str] = set()
    for number, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        sku, name = _cell(row, columns, "sku"), _cell(row, columns, "name")
        try:
            if not sku:
                raise ValueError("no product code")
            if not name:
                raise ValueError("no product name")
            if sku in seen:
                raise ValueError(f"product code {sku} appears more than once")
            seen.add(sku)
            products.append(
                MasterProduct(
                    sku=sku,
                    name=name,
                    unit=_cell(row, columns, "unit"),
                    moq=_whole(_cell(row, columns, "moq"), label.get("moq", "")),
                    max_qty=_whole(_cell(row, columns, "max_qty"), label.get("max_qty", "")),
                    price_cents=_cents(_cell(row, columns, "price"), label.get("price", "")),
                )
            )
        except ValueError as exc:
            rejected.append({"row": number, "reason": str(exc)})
    return products, rejected


def _split(text: str) -> list[str]:
    return [part.strip().lower() for part in re.split(r"[;,\s]+", text) if part.strip()]


def parse_customers(
    rows: list[list[str]], mapping: dict[str, str] | None = None
) -> tuple[list[MasterCustomer], list[dict]]:
    if not rows:
        return [], [{"row": 1, "reason": "the file is empty"}]
    header = rows[0]
    columns = _columns(header, CUSTOMER_HEADERS, mapping or {})
    for field, what in (("code", "customer code"), ("name", "customer name")):
        if field not in columns:
            return [], _missing_column(header, what)
    customers, rejected = [], []
    for number, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        code, name = _cell(row, columns, "code"), _cell(row, columns, "name")
        if not code or not name:
            reason = "no customer code" if not code else "no customer name"
            rejected.append({"row": number, "reason": reason})
            continue
        senders = _split(_cell(row, columns, "emails")) + _split(_cell(row, columns, "domains"))
        customers.append(MasterCustomer(code, name, tuple(senders)))
    return customers, rejected


def parse_purchases(
    rows: list[list[str]], mapping: dict[str, str] | None = None
) -> tuple[list[tuple[str, str]], list[dict]]:
    """(customer, item code) for every line of a past sales export: what each
    customer has been keyed in for."""
    if not rows:
        return [], [{"row": 1, "reason": "the file is empty"}]
    header = rows[0]
    columns = _columns(header, PURCHASE_HEADERS, mapping or {})
    for field, what in (("customer", "customer"), ("sku", "item code")):
        if field not in columns:
            return [], _missing_column(header, what)
    purchases, rejected = [], []
    for number, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        customer, sku = _cell(row, columns, "customer"), _cell(row, columns, "sku")
        if not customer or not sku:
            reason = "no customer" if not customer else "no item code"
            rejected.append({"row": number, "reason": reason})
            continue
        purchases.append((customer, sku))
    return purchases, rejected


def teach_purchases(
    master: MasterStore, org_id: str, purchases: list[tuple[str, str]]
) -> tuple[int, list[str]]:
    """Remember each line for the customer it names, by code or by name.
    Returns how many were learned and the customers the master does not know."""
    known = {}
    for customer in master.list_customers(org_id):
        known[normalize(customer.code)] = known[normalize(customer.name)] = customer.code
    taught, unknown = 0, []
    for customer, sku in purchases:
        code = known.get(normalize(customer))
        if code is None:
            if customer not in unknown:
                unknown.append(customer)
            continue
        master.learn_purchase(org_id, code, sku)
        taught += 1
    return taught, unknown

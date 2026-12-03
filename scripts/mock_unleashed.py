"""A stand-in for the Unleashed inventory API, for the tests and for a demo
without an Unleashed account.

    uv run python scripts/mock_unleashed.py          # http://localhost:9500
    UNLEASHED_API_URL=http://localhost:9500 ...      # point the API at it

It does what Unleashed's own documentation says (apidocs.unleashedsoftware.com
and its help centre, read 2026-12-01) and nothing that documentation leaves
open is asserted here as fact:

- every request is signed: api-auth-signature is the base64 HMAC-SHA256 of the
  query string under the API key; a wrong one is a 403;
- lists are paged, the page number in the path, {"Pagination", "Items"};
- a sales order must carry totals that add up: LineTotal = quantity x unit
  price and LineTax = LineTotal x tax rate, each to two places; SubTotal and
  TaxTotal their sums; Total the two together;
- an order number must be unique, and is made up when none is given.

Where the documentation is silent, this mock takes the stricter reading (a
half cent rounds up; a second POST to the same Guid is refused), so the
connector cannot pass here by leaning on something Unleashed may not do.
The sample data is invented.
"""

import base64
import hashlib
import hmac
import json
import uuid
from decimal import ROUND_HALF_UP, Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

API_ID, API_KEY = "mock-api-id", "mock-api-key"
CENT = Decimal("0.01")


def signature(query: str, key: str) -> str:
    digest = hmac.new(key.encode(), unquote(query).encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def product(code: str, name: str, unit: str, price: float | None, **extra) -> dict:
    return {
        "Guid": str(uuid.uuid5(uuid.NAMESPACE_URL, "product:" + code)),
        "ProductCode": code,
        "ProductDescription": name,
        "UnitOfMeasure": {"Name": unit},
        "DefaultSellPrice": price,
        "IsSellable": True,
        "Obsolete": False,
        "MinimumSaleQuantity": None,
        "TaxableSales": True,
        "SellPriceTier1": {"Name": "Trade", "Value": None},
        **extra,
    }


def customer(code: str, name: str, email: str, **extra) -> dict:
    return {
        "Guid": str(uuid.uuid5(uuid.NAMESPACE_URL, "customer:" + code)),
        "CustomerCode": code,
        "CustomerName": name,
        "Email": email,
        "EmailCC": None,
        "Contacts": [],
        "Currency": {"CurrencyCode": "AUD"},
        "DefaultWarehouse": None,
        "TaxCode": "G.S.T.",
        "TaxRate": 0.1,
        "Taxable": True,
        "DiscountRate": 0,
        "SellPriceTier": None,
        "StopCredit": False,
        "Obsolete": False,
        **extra,
    }


class MockUnleashed:
    def __init__(self, api_id: str = API_ID, api_key: str = API_KEY) -> None:
        self.api_id, self.api_key = api_id, api_key
        self.products = [
            product("LED-B600-40", "LED batten 600mm 20W 4000K", "each", 18.5),
            product("TPS-25-100", "2.5mm twin and earth cable 100m", "roll", 112.25),
            product("LUG-16", "16mm2 copper cable lug bag of 10", "bag", None),
        ]
        self.customers = [
            customer("ACME", "Acme Electrical", "orders@acme.test"),
            customer("HARBOUR", "Harbour Sparks", "tony@harbour.test"),
        ]
        self.customer_prices: dict[tuple[str, str], float] = {("ACME", "LED-B600-40"): 17.0}
        self.warehouses = [{"WarehouseCode": "MAIN", "IsDefault": True, "Obsolete": False}]
        self.currencies = [{"CurrencyCode": "AUD", "DefaultSellRate": None}]
        self.orders: list[dict] = []
        self.calls: list[tuple[str, str]] = []

    # --- reading -----------------------------------------------------------

    def _page(self, items: list[dict], page: int, query: dict) -> dict:
        size = min(int(query.get("pageSize", ["200"])[0]), 1000)
        pages = max(1, -(-len(items) // size))
        return {
            "Pagination": {
                "NumberOfItems": len(items),
                "PageSize": size,
                "PageNumber": page,
                "NumberOfPages": pages,
            },
            "Items": items[(page - 1) * size : page * size],
        }

    def _products(self, query: dict) -> list[dict]:
        found = [p for p in self.products if not p["Obsolete"]]
        if "productCode" in query:
            found = [p for p in found if p["ProductCode"].startswith(query["productCode"][0])]
        for_customer = query.get("customerCode", [None])[0]
        return [
            {**p, "CustomerSellPrice": self.customer_prices.get((for_customer, p["ProductCode"]))}
            for p in found
        ]

    def _customers(self, query: dict) -> list[dict]:
        found = [c for c in self.customers if not c["Obsolete"]]
        if "customerCode" in query:
            found = [c for c in found if c["CustomerCode"].startswith(query["customerCode"][0])]
        return found

    def _orders(self, query: dict) -> list[dict]:
        for key, field in (("sourceId", "SourceId"), ("orderNumber", "OrderNumber")):
            if key in query:
                return [o for o in self.orders if o.get(field) == query[key][0]]
        return self.orders

    # --- writing -----------------------------------------------------------

    def _create_order(self, guid: str, order: dict) -> tuple[int, dict]:
        def refuse(description: str) -> tuple[int, dict]:
            return 400, {"Description": description}

        for field in ("Customer", "ExchangeRate", "OrderStatus", "SalesOrderLines", "SubTotal",
                      "Tax", "TaxRate", "TaxTotal", "Total"):  # fmt: skip
            if order.get(field) in (None, [], {}):
                return refuse(f"{field} is required")
        if order["OrderStatus"] not in ("Parked", "Completed"):
            return refuse("OrderStatus must be Parked or Completed")
        code = order["Customer"].get("CustomerCode")
        buyer = next((c for c in self.customers if c["CustomerCode"] == code), None)
        if buyer is None:
            return refuse(f"Customer {code} does not exist")
        currency = (order.get("Currency") or {}).get("CurrencyCode")
        if currency and currency != buyer["Currency"]["CurrencyCode"]:
            return refuse("Currency must match the customer's currency")
        if any(o["Guid"] == guid for o in self.orders):
            return refuse(f"A sales order with Guid {guid} already exists")
        number = order.get("OrderNumber") or f"SO-{len(self.orders) + 1:08d}"
        if any(o["OrderNumber"] == number for o in self.orders):
            return refuse(f"OrderNumber {number} must be unique")
        known = {p["ProductCode"] for p in self.products}
        sub = tax = Decimal(0)
        for line in order["SalesOrderLines"]:
            sku = (line.get("Product") or {}).get("ProductCode")
            if sku not in known:
                return refuse(f"Product {sku} does not exist")
            total = money(Decimal(str(line["OrderQuantity"])) * Decimal(str(line["UnitPrice"])))
            line_tax = money(total * Decimal(str(line.get("TaxRate", order["TaxRate"]))))
            if money(line["LineTotal"]) != total or money(line["LineTax"]) != line_tax:
                return refuse(f"Line {line.get('LineNumber')}: LineTotal or LineTax is not correct")
            sub, tax = sub + total, tax + line_tax
        sent = (money(order["SubTotal"]), money(order["TaxTotal"]), money(order["Total"]))
        if sent != (sub, tax, sub + tax):
            return refuse("SubTotal, TaxTotal or Total is not correct")
        stored = {**order, "Guid": guid, "OrderNumber": number}
        self.orders.append(stored)
        return 200, stored

    # --- the wire ----------------------------------------------------------

    def handle(self, method: str, url: str, headers: dict, body: bytes) -> tuple[int, object]:
        """One request in, (status, JSON-able body) out."""
        parts = urlsplit(url)
        self.calls.append((method, parts.path + ("?" + parts.query if parts.query else "")))
        headers = {k.lower(): v for k, v in headers.items()}
        expected = signature(parts.query, self.api_key)
        if headers.get("api-auth-id") != self.api_id or headers.get(
            "api-auth-signature"
        ) != expected:  # fmt: skip
            return 403, {"Description": "Method authentication failed"}
        if not headers.get("client-type"):
            return 403, {"Description": "client-type is required"}
        query = parse_qs(parts.query)
        resource, _, rest = parts.path.strip("/").partition("/")
        lists = {"Products": self._products, "Customers": self._customers,
                 "SalesOrders": self._orders}  # fmt: skip
        if method == "GET" and resource in lists:
            return 200, self._page(lists[resource](query), int(rest or 1), query)
        if method == "GET" and resource == "Warehouses":
            return 200, self._page(self.warehouses, int(rest or 1), query)
        if method == "GET" and resource == "Currencies":
            return 200, {"Items": self.currencies}
        if method == "POST" and resource == "SalesOrders" and rest:
            return self._create_order(rest, json.loads(body))
        return 404, {"Description": "Endpoint does not exist"}


def main() -> None:
    mock = MockUnleashed()

    class Handler(BaseHTTPRequestHandler):
        def _serve(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            status, payload = mock.handle(
                self.command, self.path, dict(self.headers), self.rfile.read(length)
            )
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = _serve  # noqa: N815

    print(f"mock Unleashed on http://localhost:9500  (API id {API_ID}, key {API_KEY})")
    HTTPServer(("127.0.0.1", 9500), Handler).serve_forever()


if __name__ == "__main__":
    main()

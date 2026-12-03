"""Unleashed (unleashedsoftware.com).

Written from Unleashed's API documentation (apidocs.unleashedsoftware.com and
its help centre) as read on 2026-12-01, and tested against a stand-in built
from the same pages. It has NOT been run against a live Unleashed account:
scripts/erp_check.py is the first thing to run against one.

An order is written "Parked" -- Unleashed's draft -- so the customer's staff
release it themselves. Prices are the ones Unleashed reports for that
customer and product at that moment: the customer's own price, else the
price of the customer's tier, else the default sell price. What the
documentation does not settle is refused rather than guessed: a customer
with a standing discount, a product with no sell price.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import quote, unquote, urlencode

import httpx

from order_desk.api.master import MasterCustomer, MasterProduct
from order_desk.erp.base import ErpRejected

API_URL = "https://api.unleashedsoftware.com"
# how Unleashed asks callers to name themselves: free text, lower case
CLIENT_TYPE = "emailorders/draftorders"
PAGE_SIZE = 1000  # the most a page may hold
CENT = Decimal("0.01")


def _decimal(value) -> Decimal:
    return Decimal(str(value))


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _said(response: httpx.Response) -> str:
    """Unleashed's own words for a refusal, whatever shape they came in."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:500]
    if isinstance(body, dict) and body.get("Description"):
        return str(body["Description"])
    return json.dumps(body)[:500]


class UnleashedConnector:
    def __init__(
        self,
        api_id: str,
        api_key: str,
        base_url: str = API_URL,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._id, self._key = api_id, api_key
        self._http = httpx.Client(base_url=base_url, transport=transport, timeout=30.0)

    def _send(self, method: str, path: str, params: dict | None = None, body=None) -> dict:
        query = urlencode(params or {}, quote_via=quote)
        # the signature covers the query string alone, empty when there is none
        signed = hmac.new(self._key.encode(), unquote(query).encode(), hashlib.sha256).digest()
        response = self._http.request(
            method,
            path + (f"?{query}" if query else ""),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "api-auth-id": self._id,
                "api-auth-signature": base64.b64encode(signed).decode(),
                "client-type": CLIENT_TYPE,
            },
            content=json.dumps(body) if body is not None else None,
        )
        if response.status_code == 403:
            raise ErpRejected("Unleashed refused the API id or key (403)")
        if response.status_code in (400, 404, 405):
            raise ErpRejected(f"Unleashed refused the request: {_said(response)}")
        if response.is_error:  # its fault or a passing one: worth another try
            raise httpx.HTTPStatusError(
                f"Unleashed answered {response.status_code}: {response.text[:300]}",
                request=response.request,
                response=response,
            )
        return response.json()

    def _all(self, resource: str, params: dict | None = None) -> list[dict]:
        """Every record of a paged list."""
        items, page = [], 1
        while True:
            data = self._send(
                "GET", f"/{resource}/{page}", {**(params or {}), "pageSize": PAGE_SIZE}
            )
            items += data["Items"]
            if page >= data["Pagination"]["NumberOfPages"]:
                return items
            page += 1

    def check(self) -> str:
        self._send("GET", "/Currencies")
        return "Unleashed accepted the API id and key"

    def products(self) -> list[MasterProduct]:
        products = []
        for p in self._all("Products"):
            if p.get("IsSellable") is False:
                continue
            price, least = p.get("DefaultSellPrice"), p.get("MinimumSaleQuantity")
            products.append(
                MasterProduct(
                    sku=p["ProductCode"],
                    name=p["ProductDescription"],
                    unit=(p.get("UnitOfMeasure") or {}).get("Name") or "",
                    moq=int(least) if least and float(least) == int(least) else None,
                    price_cents=None if price is None else int(_money(_decimal(price)) * 100),
                )
            )
        return products

    def customers(self) -> list[MasterCustomer]:
        customers = []
        for c in self._all("Customers", {"includeAllContacts": "true"}):
            written = [c.get("Email"), c.get("EmailCC")]
            written += [contact.get("EmailAddress") for contact in c.get("Contacts") or []]
            addresses = []
            for text in written:
                for address in (text or "").replace(";", ",").split(","):
                    address = address.strip().lower()
                    if "@" in address and address not in addresses:
                        addresses.append(address)
            customers.append(MasterCustomer(c["CustomerCode"], c["CustomerName"], tuple(addresses)))
        return customers

    def _one(self, resource: str, field: str, code: str, params: dict) -> dict | None:
        """The record with exactly this code: the filter matches by prefix."""
        return next((r for r in self._all(resource, params) if r[field] == code), None)

    def _price(self, product: dict, customer: dict) -> Decimal | None:
        """What Unleashed reports this customer pays for this product."""
        if product.get("CustomerSellPrice") is not None:
            return _decimal(product["CustomerSellPrice"])
        tiers = (product.get(f"SellPriceTier{n}") or {} for n in range(1, 11))
        for tier in tiers:
            named = customer.get("SellPriceTier") and tier.get("Name") == customer["SellPriceTier"]
            if named and tier.get("Value") is not None:
                return _decimal(tier["Value"])
        price = product.get("DefaultSellPrice")
        return None if price is None else _decimal(price)

    def create_order(self, order: dict) -> str:
        order_id, code = order["order_id"], order["customer_code"]
        already = self._written(order_id)
        if already:
            return already

        customer = self._one("Customers", "CustomerCode", code, {"customerCode": code})
        if customer is None:
            raise ErpRejected(f"customer {code} is not in Unleashed")
        if _decimal(customer.get("DiscountRate") or 0) != 0:
            raise ErpRejected(
                f"customer {code} has a standing discount in Unleashed, which this "
                "connection does not apply: enter this order there by hand"
            )
        taxed = customer.get("Taxable") is not False
        rate = _decimal(customer.get("TaxRate") or 0) if taxed else Decimal(0)

        lines, sub, tax = [], Decimal(0), Decimal(0)
        for number, line in enumerate(order["lines"], start=1):
            sku = line["sku"]
            product = self._one(
                "Products", "ProductCode", sku, {"productCode": sku, "customerCode": code}
            )
            if product is None:
                raise ErpRejected(f"{sku} is not in Unleashed")
            price = self._price(product, customer)
            if price is None:
                raise ErpRejected(f"{sku} has no sell price in Unleashed")
            line_rate = rate if product.get("TaxableSales") is not False else Decimal(0)
            total = _money(_decimal(line["quantity"]) * price)
            line_tax = _money(total * line_rate)
            sub, tax = sub + total, tax + line_tax
            lines.append(
                {
                    "LineNumber": number,
                    "Product": {"ProductCode": sku},
                    "OrderQuantity": line["quantity"],
                    "UnitPrice": float(price),
                    "LineTotal": float(total),
                    "TaxRate": float(line_rate),
                    "LineTax": float(line_tax),
                }
            )

        currency = (customer.get("Currency") or {}).get("CurrencyCode")
        rates = {c["CurrencyCode"]: c.get("DefaultSellRate") for c in self._currencies()}
        warehouse = (customer.get("DefaultWarehouse") or {}).get("WarehouseCode")
        warehouse = warehouse or self._default_warehouse()
        comments = [
            order.get("notes"),
            f"Ordered by: {order['buyer_name']}" if order.get("buyer_name") else None,
            f"Read from the customer's email ({order_id}). Check before placing.",
        ]
        body = {
            "Guid": str(uuid.uuid5(uuid.NAMESPACE_URL, f"order:{order_id}")),
            "OrderStatus": "Parked",
            "OrderDate": order["order_date"],
            "Customer": {"CustomerCode": code},
            "CustomerRef": (order.get("customer_po") or "")[:500] or None,
            "SourceId": order_id,
            "Comments": "\n".join(text for text in comments if text)[:2048],
            "DeliveryStreetAddress": (order.get("delivery_address") or "")[:500] or None,
            "Currency": {"CurrencyCode": currency} if currency else None,
            "ExchangeRate": float(rates.get(currency) or 1),
            "Warehouse": {"WarehouseCode": warehouse} if warehouse else None,
            "Tax": {"TaxCode": customer["TaxCode"]}
            if customer.get("TaxCode")
            else {"TaxRate": float(rate)},
            "TaxRate": float(rate),
            "SalesOrderLines": lines,
            "SubTotal": float(sub),
            "TaxTotal": float(tax),
            "Total": float(sub + tax),
        }
        body = {key: value for key, value in body.items() if value is not None}
        created = self._send("POST", f"/SalesOrders/{body['Guid']}", body=body)
        number = created.get("OrderNumber") if isinstance(created, dict) else None
        if number:
            return number
        return self._written(order_id) or body["Guid"]

    def _written(self, order_id: str) -> str | None:
        """The number of the order already written for this order id. The
        result is checked, not trusted: a filter that matched loosely would
        hand back somebody else's order."""
        found = self._all("SalesOrders", {"sourceId": order_id})
        return next((o["OrderNumber"] for o in found if o.get("SourceId") == order_id), None)

    def _currencies(self) -> list[dict]:
        data = self._send("GET", "/Currencies")  # not a paged list
        return data["Items"] if isinstance(data, dict) else data

    def _default_warehouse(self) -> str | None:
        warehouses = [w for w in self._all("Warehouses") if not w.get("Obsolete")]
        chosen = next((w for w in warehouses if w.get("IsDefault")), None)
        return chosen["WarehouseCode"] if chosen else None

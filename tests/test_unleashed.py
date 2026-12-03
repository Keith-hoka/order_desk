"""The Unleashed connector, against a stand-in that does what Unleashed's
documentation says. No test here reaches the real service."""

import importlib.util
import json

import httpx
import pytest

from order_desk.erp.base import ErpRejected
from order_desk.erp.unleashed import UnleashedConnector

spec = importlib.util.spec_from_file_location("mock_unleashed", "scripts/mock_unleashed.py")
mock_unleashed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mock_unleashed)


def order(**changes) -> dict:
    """An approved order as the order store hands it to a connector."""
    base = {
        "order_id": "ORD-1A2B3C4D",
        "order_date": "2026-11-30",
        "customer_code": "ACME",
        "customer_name": "Acme Electrical",
        "customer_po": "PO-4471",
        "delivery_address": "19 Example Rd, Botany",
        "buyer_name": "Dana",
        "notes": "by Friday",
        "lines": [
            {"sku": "LED-B600-40", "product_name": "LED batten", "quantity": 6, "unit": "each",
             "unit_price_cents": 0},
            {"sku": "TPS-25-100", "product_name": "Cable", "quantity": 3, "unit": "roll",
             "unit_price_cents": 0},
        ],
    }  # fmt: skip
    return {**base, **changes}


@pytest.fixture
def unleashed():
    return mock_unleashed.MockUnleashed()


def connect(unleashed, key=mock_unleashed.API_KEY) -> UnleashedConnector:
    def send(request: httpx.Request) -> httpx.Response:
        status, payload = unleashed.handle(
            request.method, str(request.url), dict(request.headers), request.content
        )
        return httpx.Response(status, json=payload)

    return UnleashedConnector(
        mock_unleashed.API_ID, key, "https://unleashed.test", httpx.MockTransport(send)
    )


def test_a_request_is_signed_the_way_the_documentation_says(unleashed) -> None:
    """HMAC-SHA256 of the query string alone, under the API key, base64."""
    seen = []

    def send(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"Items": []})

    erp = UnleashedConnector("my-id", "my-key", "https://unleashed.test", httpx.MockTransport(send))
    erp.check()

    (request,) = seen
    assert request.headers["api-auth-id"] == "my-id"
    assert request.headers["api-auth-signature"] == mock_unleashed.signature(
        request.url.query.decode(), "my-key"
    )
    assert request.headers["accept"] == request.headers["content-type"] == "application/json"
    assert request.headers["client-type"]


def test_a_wrong_key_is_refused_in_plain_words(unleashed) -> None:
    with pytest.raises(ErpRejected, match="API id or key"):
        connect(unleashed, key="not-the-key").check()


def test_products_come_from_every_page(unleashed) -> None:
    unleashed.products += [
        mock_unleashed.product(f"X-{i:04d}", f"Part {i}", "each", 1.0) for i in range(1100)
    ]
    unleashed.products.append(
        mock_unleashed.product("SVC-1", "Freight", "each", 20.0, IsSellable=False)
    )

    products = connect(unleashed).products()

    assert len(products) == 3 + 1100  # two pages; the one not for sale is left out
    batten = next(p for p in products if p.sku == "LED-B600-40")
    assert (batten.name, batten.unit, batten.price_cents) == (
        "LED batten 600mm 20W 4000K",
        "each",
        1850,
    )


def test_customers_carry_every_address_they_order_from(unleashed) -> None:
    unleashed.customers[0]["EmailCC"] = "Accounts@Acme.test"
    unleashed.customers[0]["Contacts"] = [
        {"EmailAddress": "dana@acme.test"},
        {"EmailAddress": None},
    ]

    customers = connect(unleashed).customers()

    acme = next(c for c in customers if c.code == "ACME")
    assert acme.name == "Acme Electrical"
    assert acme.senders == ("orders@acme.test", "accounts@acme.test", "dana@acme.test")


def test_an_order_is_written_as_a_parked_draft_with_totals_that_add_up(unleashed) -> None:
    ref = connect(unleashed).create_order(order())

    (stored,) = unleashed.orders
    assert ref == stored["OrderNumber"] == "SO-00000001"
    assert stored["OrderStatus"] == "Parked"
    assert stored["Customer"] == {"CustomerCode": "ACME"}
    assert (stored["CustomerRef"], stored["SourceId"]) == ("PO-4471", "ORD-1A2B3C4D")
    assert stored["OrderDate"] == "2026-11-30"
    assert "by Friday" in stored["Comments"] and "Dana" in stored["Comments"]
    assert stored["DeliveryStreetAddress"] == "19 Example Rd, Botany"
    assert stored["Warehouse"] == {"WarehouseCode": "MAIN"}
    assert (stored["Tax"], stored["TaxRate"], stored["ExchangeRate"]) == (
        {"TaxCode": "G.S.T."},
        0.1,
        1.0,
    )
    batten, cable = stored["SalesOrderLines"]
    # this customer's own price for the batten, the list price for the cable
    assert (batten["Product"], batten["OrderQuantity"], batten["UnitPrice"]) == (
        {"ProductCode": "LED-B600-40"},
        6,
        17.0,
    )
    assert (batten["LineTotal"], batten["LineTax"]) == (102.0, 10.2)
    assert (cable["UnitPrice"], cable["LineTotal"], cable["LineTax"]) == (112.25, 336.75, 33.68)
    assert (stored["SubTotal"], stored["TaxTotal"], stored["Total"]) == (438.75, 43.88, 482.63)


def test_sending_the_same_order_again_returns_the_first_reference(unleashed) -> None:
    erp = connect(unleashed)

    first = erp.create_order(order())
    second = erp.create_order(order())

    assert first == second
    assert len(unleashed.orders) == 1


def test_a_customer_in_a_price_tier_gets_that_tiers_price(unleashed) -> None:
    unleashed.customers[1]["SellPriceTier"] = "Trade"
    unleashed.products[1]["SellPriceTier1"] = {"Name": "Trade", "Value": 99.0}

    connect(unleashed).create_order(order(customer_code="HARBOUR"))

    batten, cable = unleashed.orders[0]["SalesOrderLines"]
    assert (batten["UnitPrice"], cable["UnitPrice"]) == (18.5, 99.0)


def test_a_customer_who_is_not_taxed_gets_no_tax(unleashed) -> None:
    unleashed.customers[0].update(Taxable=False, TaxRate=0.0)

    connect(unleashed).create_order(order())

    stored = unleashed.orders[0]
    assert (stored["TaxTotal"], stored["Total"]) == (0.0, stored["SubTotal"])


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"customer_code": "NOBODY"}, "customer NOBODY"),
        ({"lines": [{"sku": "GONE-1", "quantity": 1}]}, "GONE-1"),
        ({"lines": [{"sku": "LUG-16", "quantity": 2}]}, "LUG-16 has no sell price"),
    ],
)
def test_an_order_unleashed_cannot_take_is_refused_naming_what_is_wrong(
    unleashed, change, said
) -> None:
    with pytest.raises(ErpRejected, match=said):
        connect(unleashed).create_order(order(**change))

    assert unleashed.orders == []


def test_a_standing_discount_is_not_guessed_at(unleashed) -> None:
    """The documentation does not say how a customer's discount enters the
    totals: an order priced wrong is worse than one keyed by hand."""
    unleashed.customers[0]["DiscountRate"] = 5

    with pytest.raises(ErpRejected, match="discount"):
        connect(unleashed).create_order(order())


def test_what_unleashed_says_when_it_refuses_reaches_the_reader(unleashed) -> None:
    unleashed.customers[0]["Currency"] = {"CurrencyCode": "AUD"}
    erp = connect(unleashed)
    unleashed.currencies = [{"CurrencyCode": "AUD", "DefaultSellRate": None}]
    original = unleashed._create_order
    unleashed._create_order = lambda guid, body: (
        400,
        {"Description": "Customer is on stop credit"},
    )

    with pytest.raises(ErpRejected, match="stop credit"):
        erp.create_order(order())
    unleashed._create_order = original


def test_a_server_error_is_not_a_refusal_so_the_job_tries_again(unleashed) -> None:
    def send(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="try later")

    erp = UnleashedConnector("id", "key", "https://unleashed.test", httpx.MockTransport(send))

    with pytest.raises(httpx.HTTPStatusError):
        erp.check()


def test_the_body_sent_is_json_unleashed_can_parse(unleashed) -> None:
    connect(unleashed).create_order(order())

    json.dumps(unleashed.orders[0])  # every value is a plain JSON type


def test_an_order_found_by_another_source_id_is_not_taken_for_this_one(unleashed) -> None:
    """Should the live filter match loosely, someone else's order number must
    not be recorded as ours while nothing is written."""
    unleashed._orders = lambda query: unleashed.orders  # a filter that filters nothing
    unleashed.orders.append({"Guid": "g", "OrderNumber": "SO-OTHER", "SourceId": "ORD-OTHER"})

    ref = connect(unleashed).create_order(order())

    assert ref != "SO-OTHER" and len(unleashed.orders) == 2

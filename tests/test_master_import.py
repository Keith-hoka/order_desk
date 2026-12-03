"""Importing an org's products and customers from a spreadsheet or CSV."""

import base64

from builders import ADMIN, REVIEWER, auth, make_client
from test_attachments import xlsx_bytes

from order_desk.api.master_import import parse_customers, parse_products, table_of

PRODUCTS_CSV = (
    "Item Code,Description,UOM,Min Qty,Max Qty,Sell Price\n"
    "BRK-20,20A single pole breaker,pcs,10,500,12.50\n"
    "CAB-25,2.5mm twin and earth cable 100m,roll,,,$189.00\n"
    ",missing code,pcs,,,\n"
    "LED-12,,each,,,\n"
    "BAD-1,Bad numbers,each,ten,,\n"
)


def test_headers_are_recognised_by_what_they_mean() -> None:
    products, rejected = parse_products(table_of("products.csv", PRODUCTS_CSV.encode()))

    assert [(p.sku, p.name, p.unit, p.moq, p.max_qty, p.price_cents) for p in products] == [
        ("BRK-20", "20A single pole breaker", "pcs", 10, 500, 1250),
        ("CAB-25", "2.5mm twin and earth cable 100m", "roll", None, None, 18900),
    ]
    assert rejected == [
        {"row": 4, "reason": "no product code"},
        {"row": 5, "reason": "no product name"},
        {"row": 6, "reason": "Min Qty is not a whole number: ten"},
    ]


def test_chinese_headers_and_a_workbook_work_too() -> None:
    csv = "产品编号,品名,单位,单价\nA-1,电线,卷,25\n".encode("gbk")

    products, rejected = parse_products(table_of("产品.csv", csv))
    from_xlsx, _ = parse_products(table_of("p.xlsx", xlsx_bytes(2)), mapping={"name": "SKU"})

    assert [(p.sku, p.name, p.unit, p.price_cents) for p in products] == [
        ("A-1", "电线", "卷", 2500)
    ]
    assert rejected == []
    assert [p.sku for p in from_xlsx] == ["SKU-0", "SKU-1"]


def test_a_file_without_a_code_or_name_column_says_which() -> None:
    products, rejected = parse_products(table_of("x.csv", b"foo,bar\n1,2\n"))

    assert products == []
    assert rejected == [{"row": 1, "reason": "no column for the product code (headers: foo, bar)"}]


def test_customers_with_their_sender_addresses() -> None:
    csv = (
        "Customer Code,Company Name,Email,Domain\n"
        "C001,Acme Electrical,Orders@Acme.test; buyer@acme.test,acme.test\n"
        "C002,Harbour Sparks,,\n"
        ",No Code,,\n"
    )

    customers, rejected = parse_customers(table_of("customers.csv", csv.encode()))

    assert [(c.code, c.name, c.senders) for c in customers] == [
        ("C001", "Acme Electrical", ("orders@acme.test", "buyer@acme.test", "acme.test")),
        ("C002", "Harbour Sparks", ()),
    ]
    assert rejected == [{"row": 4, "reason": "no customer code"}]


def _upload(client, path, name, data, headers=None, **extra):
    body = {"name": name, "content_base64": base64.b64encode(data).decode(), **extra}
    return client.post(path, headers=headers or auth(ADMIN), json=body)


def test_an_admin_imports_products_and_gets_the_rejects_back() -> None:
    client = make_client()

    resp = _upload(client, "/org/products/import", "products.csv", PRODUCTS_CSV.encode())

    assert resp.status_code == 200
    assert (resp.json()["imported"], len(resp.json()["rejected"])) == (2, 3)
    found = client.get("/org/products?q=BRK-20", headers=auth()).json()
    assert [p["sku"] for p in found] == ["BRK-20"]
    event = client.get("/org/audit", headers=auth(ADMIN)).json()[0]
    assert (event["action"], event["detail"]["imported"]) == ("master.products.imported", 2)


def test_products_missing_from_the_file_are_deactivated_only_on_request() -> None:
    client = make_client()
    before = len(client.app.state.master.list_products("org-a"))

    kept = _upload(client, "/org/products/import", "p.csv", PRODUCTS_CSV.encode())
    cut = _upload(
        client, "/org/products/import", "p.csv", PRODUCTS_CSV.encode(), deactivate_missing=True
    )

    assert kept.json()["deactivated"] == 0
    assert cut.json()["deactivated"] == before
    assert len(client.app.state.master.list_products("org-a")) == 2


def test_import_is_for_admins_and_stays_in_their_org() -> None:
    client = make_client()

    refused = _upload(
        client, "/org/products/import", "p.csv", PRODUCTS_CSV.encode(), headers=auth(REVIEWER)
    )
    _upload(client, "/org/products/import", "p.csv", PRODUCTS_CSV.encode())

    assert refused.status_code == 403
    assert client.get("/org/products?q=BRK-20", headers=auth(org_id="org-b")).json() == []


def test_customers_are_imported() -> None:
    client = make_client()
    csv = b"code,name,email\nC900,New Customer,buyer@new.test\n"

    resp = _upload(client, "/org/customers/import", "c.csv", csv)

    assert resp.json()["imported"] == 1
    assert client.app.state.master.get_customer("org-a", "C900").senders == ("buyer@new.test",)


def test_a_file_that_is_not_a_table_is_refused() -> None:
    client = make_client()

    assert _upload(client, "/org/products/import", "p.pdf", b"%PDF-1.7 x").status_code == 400


def test_an_admin_sees_and_deletes_aliases() -> None:
    client = make_client()
    master = client.app.state.master
    for alias in master.aliases("org-a"):
        master.delete_alias("org-a", alias.mention, alias.customer_code)
    master.learn_alias("org-a", "the usual", "BRK-20", "C001", "review")

    listed = client.get("/org/aliases", headers=auth(ADMIN)).json()
    deleted = client.request(
        "DELETE",
        "/org/aliases",
        headers=auth(ADMIN),
        json={"mention": "the usual", "customer_code": "C001"},
    )

    assert listed == [
        {
            "mention": "the usual",
            "sku": "BRK-20",
            "customer_code": "C001",
            "source": "review",
            "uses": 1,
        }
    ]
    assert deleted.status_code == 200
    assert master.aliases("org-a") == []
    assert client.get("/org/aliases", headers=auth(REVIEWER)).status_code == 403


def test_a_code_that_appears_twice_is_reported_not_silently_overwritten() -> None:
    csv = b"sku,name\nA-1,First\nA-1,Second\nB-1,Other\n"

    products, rejected = parse_products(table_of("p.csv", csv))

    assert [(p.sku, p.name) for p in products] == [("A-1", "First"), ("B-1", "Other")]
    assert rejected == [{"row": 3, "reason": "product code A-1 appears more than once"}]


def test_past_sales_lines_teach_what_each_customer_orders() -> None:
    from order_desk.api.master import InMemoryMasterStore, MasterCustomer
    from order_desk.api.master_import import parse_purchases, teach_purchases

    rows = [
        ["Invoice No", "Customer", "Date", "Item Code", "Qty"],
        ["INV-1", "Acme Electrical", "2026-03-01", "LED-60", "10"],
        ["INV-2", "c002", "2026-03-02", "BRK-20", "5"],
        ["INV-3", "Somebody Else", "2026-03-03", "BRK-20", "5"],
        ["INV-4", "Acme Electrical", "2026-03-04", "", "5"],
    ]
    store = InMemoryMasterStore()
    store.upsert_customers(
        "org-a", [MasterCustomer("C001", "Acme Electrical"), MasterCustomer("C002", "Harbour")]
    )

    purchases, rejected = parse_purchases(rows)
    taught, unknown = teach_purchases(store, "org-a", purchases)

    assert rejected == [{"row": 5, "reason": "no item code"}]
    assert (taught, unknown) == (2, ["Somebody Else"])
    assert store.bought("org-a", "C001") == {"LED-60"}
    assert store.bought("org-a", "C002") == {"BRK-20"}

"""Approved orders as a file the customer's system imports, each one once."""

import threading

import pytest
from builders import ADMIN, REVIEWER, SECRET, auth, order_item
from db_backends import fresh_engine, sql_urls
from fastapi.testclient import TestClient
from store_backend import seed_master, with_customer

from order_desk.api.app import create_app
from order_desk.api.config import Settings
from order_desk.db.orders import SqlOrderStore
from order_desk.export.profiles import load_profiles, render_csv
from order_desk.fulfillment.erp import ErpLine, ErpOrder
from order_desk.fulfillment.notify import MockNotifier


def erp_order(org_id="org-a", po="PO-1", amends=None, **extra) -> ErpOrder:
    values = {
        "customer_po": po,
        "delivery_address": "19 Example Rd",
        "buyer_name": "Dana",
        "lines": [
            ErpLine("BRK-20", "20A breaker", 12, "pcs", 1250),
            ErpLine("CAB-25", "Cable", 3, "roll", 0),
        ],
        "amends": amends,
        "customer_code": "C001",
        "customer_name": "Acme Electrical",
        "org_id": org_id,
        "item_id": "EXC-1",
        "order_date": "2026-11-30",
        "notes": "by Friday",
        "created_by": "ann@a.test",
    }  # fmt: skip
    return ErpOrder(**{**values, **extra})


@pytest.fixture(params=sql_urls(), ids=lambda url: url.split(":")[0])
def orders(request):
    return SqlOrderStore(fresh_engine(request.param))


def test_an_approved_order_waits_for_export(orders) -> None:
    receipt = orders.submit(erp_order())

    (waiting,) = orders.waiting("org-a")
    assert waiting["order_id"] == receipt.order_id
    assert (waiting["customer_name"], waiting["order_date"], len(waiting["lines"])) == (
        "Acme Electrical",
        "2026-11-30",
        2,
    )
    assert orders.waiting("org-b") == []


def test_a_batch_takes_every_waiting_order_exactly_once(orders) -> None:
    first, second = orders.submit(erp_order()), orders.submit(erp_order(po="PO-2"))

    batch = orders.create_batch("org-a", "generic", "boss@a.test")

    assert (batch["profile"], batch["created_by"]) == ("generic", "boss@a.test")
    assert batch["order_count"] == 2
    assert orders.waiting("org-a") == []
    assert orders.create_batch("org-a", "generic", "boss@a.test") is None
    ids = [o["order_id"] for o in orders.batch_orders("org-a", batch["id"])]
    assert ids == [first.order_id, second.order_id]
    assert [b["id"] for b in orders.batches("org-a")] == [batch["id"]]


def test_a_batch_belongs_to_its_org(orders) -> None:
    orders.submit(erp_order())
    batch = orders.create_batch("org-a", "generic", "boss@a.test")

    assert orders.batch_orders("org-b", batch["id"]) is None
    assert orders.batches("org-b") == []


def test_an_amendment_of_an_exported_order_is_set_aside(orders) -> None:
    """It must not be exported as if it were a new order; a person decides."""
    original = orders.submit(erp_order())
    orders.create_batch("org-a", "generic", "boss@a.test")

    amended = orders.submit(erp_order(amends=original.order_id))

    assert orders.waiting("org-a") == []
    assert [o["order_id"] for o in orders.changed("org-a")] == [amended.order_id]
    assert orders.create_batch("org-a", "generic", "boss@a.test") is None


def test_an_amendment_before_export_replaces_the_order_it_amends(orders) -> None:
    original = orders.submit(erp_order())

    amended = orders.submit(erp_order(amends=original.order_id))

    assert [o["order_id"] for o in orders.waiting("org-a")] == [amended.order_id]


def test_a_second_amendment_after_export_is_still_set_aside(orders) -> None:
    original = orders.submit(erp_order())
    orders.create_batch("org-a", "generic", "boss@a.test")
    first = orders.submit(erp_order(amends=original.order_id))

    second = orders.submit(erp_order(amends=first.order_id))

    assert orders.waiting("org-a") == []
    assert [o["order_id"] for o in orders.changed("org-a")] == [second.order_id]


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
def test_two_exports_at_once_never_share_an_order(backend, tmp_path) -> None:
    from order_desk.db.engine import make_engine
    from order_desk.db.models import Base

    if backend == "sqlite":
        engine = make_engine(f"sqlite:///{tmp_path / 'orders.db'}")
        Base.metadata.create_all(engine)
    else:
        urls = [u for u in sql_urls() if not u.startswith("sqlite")]
        if not urls:
            pytest.skip("TEST_DATABASE_URL not set")
        engine = fresh_engine(urls[0])
    store = SqlOrderStore(engine)
    for n in range(20):
        store.submit(erp_order(po=f"PO-{n}"))
    made: list = []

    def export() -> None:
        made.append(store.create_batch("org-a", "generic", "boss@a.test"))

    threads = [threading.Thread(target=export) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    batches = [b for b in made if b is not None]
    exported = [o["order_id"] for b in batches for o in store.batch_orders("org-a", b["id"])]
    assert len(exported) == len(set(exported)) == 20


def test_the_generic_profile_writes_one_row_per_line() -> None:
    profile = load_profiles()["generic"]
    order = {
        "order_id": "ORD-1", "order_date": "2026-11-30", "customer_code": "C001",
        "customer_name": "Acme Electrical", "customer_po": "PO-1",
        "delivery_address": "19 Example Rd",
        "buyer_name": "Dana", "notes": "by Friday", "amends": None,
        "lines": [
            {"sku": "BRK-20", "product_name": "20A breaker", "quantity": 12, "unit": "pcs",
             "unit_price_cents": 1250},
            {"sku": "CAB-25", "product_name": "Cable", "quantity": 3, "unit": "roll",
             "unit_price_cents": 0},
        ],
    }  # fmt: skip

    rows = render_csv(profile, [order]).splitlines()

    assert rows[0].split(",")[:6] == [
        "Order ID", "Order Date", "Customer Code", "Customer Name", "Customer PO", "Item Code",
    ]  # fmt: skip
    assert len(rows) == 3
    start = "ORD-1,2026-11-30,C001,Acme Electrical,PO-1,BRK-20,20A breaker,12,pcs,,"
    assert rows[1].startswith(start)
    assert "by Friday" in rows[1]
    assert profile["source_url"] is None and "generic" in profile["label"].lower()


def test_a_value_cannot_become_a_spreadsheet_formula() -> None:
    profile = load_profiles()["generic"]
    order = {
        "order_id": "ORD-1", "order_date": "2026-11-30", "customer_code": "C001",
        "customer_name": "=HYPERLINK(1)", "customer_po": "+61 2 9999", "amends": None,
        "delivery_address": "@home", "buyer_name": "-Dana", "notes": "ok",
        "lines": [
            {"sku": "A", "product_name": "n", "quantity": 1, "unit": "", "unit_price_cents": 0}
        ],
    }  # fmt: skip

    text = render_csv(profile, [order])

    assert "'=HYPERLINK" in text and "'+61 2 9999" in text and "'@home" in text and "'-Dana" in text


# --- the API on a database ---


@pytest.fixture
def client(tmp_path):
    from order_desk.review.priority import ReviewStatus  # noqa: F401

    settings = Settings(
        adapter_model="x",
        vllm_base_url="",
        vllm_api_key="",
        jwt_secret=SECRET,
        database_url=f"sqlite:///{tmp_path / 'app.db'}",
    )
    app = create_app(settings)
    seed_master(app.state.master)
    app.state.notifier = MockNotifier()
    for item in with_customer([order_item("EXC-1"), order_item("EXC-2", qty=30)]):
        app.state.review_store.add_item(item)
    return TestClient(app)


def _approve(client, item_id: str, edits=None):
    if edits:
        client.post(
            f"/exceptions/{item_id}/review",
            headers=auth(sub="ann@a.test"),
            json={"action": "edited", "edits": edits},
        )
    return client.post(
        f"/exceptions/{item_id}/review",
        headers=auth(sub="ann@a.test"),
        json={"action": "approved", "edits": {}},
    )


def test_the_order_date_is_the_emails_date(client) -> None:
    """Not the day the message reached us, and in the sender's own timezone."""
    raw = b"Date: Tue, 03 Nov 2026 08:30:00 +1100\r\nSubject: s\r\n\r\nb"
    stored = client.app.state.jobs.enqueue_email("org-a", "<d1@x>", "imap", raw, "a")
    item = with_customer([order_item("EXC-9")])[0]
    item.inbound_id = stored.payload["inbound_id"]
    client.app.state.review_store.add_item(item)

    _approve(client, "EXC-9")

    waiting = client.get("/export", headers=auth(ADMIN)).json()["waiting"]
    assert [o["order_date"] for o in waiting] == ["2026-11-03"]


def test_approved_orders_are_listed_then_exported_once(client) -> None:
    _approve(client, "EXC-1")
    _approve(client, "EXC-2")

    before = client.get("/export", headers=auth(ADMIN)).json()
    boss = auth(ADMIN, sub="boss@a.test")
    batch = client.post("/export/batches", headers=boss, json={"profile": "generic"})
    after = client.get("/export", headers=auth(ADMIN)).json()
    again = client.post("/export/batches", headers=auth(ADMIN), json={"profile": "generic"})

    assert len(before["waiting"]) == 2 and [p["name"] for p in before["profiles"]] == ["generic"]
    assert batch.status_code == 201 and batch.json()["order_count"] == 2
    assert after["waiting"] == [] and len(after["batches"]) == 1
    assert again.status_code == 409


def test_a_batch_downloads_as_csv_and_downloads_the_same_again(client) -> None:
    _approve(client, "EXC-1")
    batch = client.post("/export/batches", headers=auth(ADMIN), json={"profile": "generic"}).json()

    first = client.get(f"/export/batches/{batch['id']}/csv", headers=auth(ADMIN))
    second = client.get(f"/export/batches/{batch['id']}/csv", headers=auth(ADMIN))

    assert first.status_code == 200
    assert first.headers["content-type"].startswith("text/csv")
    assert "attachment" in first.headers["content-disposition"]
    assert first.content == second.content
    assert len(first.text.splitlines()) == 2 and "PO-9" in first.text


def test_export_is_for_admins_of_that_org(client) -> None:
    _approve(client, "EXC-1")
    batch = client.post("/export/batches", headers=auth(ADMIN), json={"profile": "generic"}).json()

    assert client.get("/export", headers=auth(REVIEWER)).status_code == 403
    other = client.get(f"/export/batches/{batch['id']}/csv", headers=auth(ADMIN, org_id="org-b"))
    assert other.status_code == 404
    assert (
        client.post("/export/batches", headers=auth(ADMIN), json={"profile": "nope"}).status_code
        == 400
    )


def test_an_order_changed_after_export_is_listed_not_re_exported(client) -> None:
    _approve(client, "EXC-1")
    client.post("/export/batches", headers=auth(ADMIN), json={"profile": "generic"})

    _approve(client, "EXC-1", edits={"line_items.0.quantity": "60"})

    state = client.get("/export", headers=auth(ADMIN)).json()
    assert state["waiting"] == []
    assert [o["item_id"] for o in state["changed"]] == ["EXC-1"]


def test_exports_are_audited(client) -> None:
    _approve(client, "EXC-1")
    boss = auth(ADMIN, sub="boss@a.test")
    batch = client.post("/export/batches", headers=boss, json={"profile": "generic"}).json()
    client.get(f"/export/batches/{batch['id']}/csv", headers=boss)

    events = client.get("/org/audit", headers=auth(ADMIN)).json()

    assert [e["action"] for e in events[:2]] == ["export.batch.downloaded", "export.batch.created"]
    assert events[1]["detail"] == {"profile": "generic", "orders": 1}


def test_without_a_database_there_is_no_export() -> None:
    from builders import make_client

    assert make_client().get("/export", headers=auth(ADMIN)).status_code == 503

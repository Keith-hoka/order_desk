"""Approved orders written straight into the customer's own system."""

import pytest
from db_backends import fresh_engine, sql_urls
from test_export import erp_order

from order_desk.db.orders import SqlOrderStore


@pytest.fixture(params=sql_urls(), ids=lambda url: url.split(":")[0])
def orders(request):
    return SqlOrderStore(fresh_engine(request.param))


def test_an_order_sent_to_the_erp_no_longer_waits_for_export(orders) -> None:
    receipt = orders.submit(erp_order())

    orders.mark_sent(receipt.order_id, "SO-00012")

    assert orders.waiting("org-a") == []
    (sent,) = orders.sent("org-a")
    assert (sent["order_id"], sent["erp_ref"]) == (receipt.order_id, "SO-00012")
    assert orders.sent("org-b") == []


def test_a_send_that_failed_stays_waiting_with_its_reason(orders) -> None:
    receipt = orders.submit(erp_order())

    orders.mark_failed(receipt.order_id, "customer C001 is on stop credit")

    (waiting,) = orders.waiting("org-a")
    assert waiting["erp_error"] == "customer C001 is on stop credit"
    orders.mark_sent(receipt.order_id, "SO-1")
    assert orders.sent("org-a")[0]["erp_error"] is None


def test_a_correction_of_an_order_already_in_the_erp_is_set_aside(orders) -> None:
    """It must not arrive there as a second, new order."""
    first = orders.submit(erp_order())
    orders.mark_sent(first.order_id, "SO-1")

    orders.submit(erp_order(amends=first.order_id))

    assert orders.waiting("org-a") == []
    assert len(orders.changed("org-a")) == 1


def test_an_order_is_read_by_its_id_only_within_its_org(orders) -> None:
    receipt = orders.submit(erp_order())

    assert orders.get("org-a", receipt.order_id)["customer_po"] == "PO-1"
    assert orders.get("org-b", receipt.order_id) is None
    assert orders.get("org-a", "ORD-NOPE") is None


# --- the jobs -----------------------------------------------------------

from types import SimpleNamespace  # noqa: E402

from order_desk.api.audit_log import InMemoryAuditLog  # noqa: E402
from order_desk.api.master import InMemoryMasterStore, MasterCustomer, MasterProduct  # noqa: E402
from order_desk.api.org_settings import InMemoryOrgSettings  # noqa: E402
from order_desk.erp.base import ErpRejected  # noqa: E402
from order_desk.jobs.handlers import build_handlers  # noqa: E402
from order_desk.jobs.queue import InMemoryJobQueue, PermanentFailure  # noqa: E402


class FakeErp:
    """Stands in for the customer's system: remembers what it was given."""

    def __init__(self) -> None:
        self.created: list[str] = []
        self.fail: Exception | None = None

    def check(self) -> str:
        return "Acme test account"

    def products(self) -> list[MasterProduct]:
        return [MasterProduct("BRK-20", "20A breaker", "each", None, None, 1250)]

    def customers(self) -> list[MasterCustomer]:
        return [MasterCustomer("C001", "Acme Electrical", ("accounts@acme.test",))]

    def create_order(self, order: dict) -> str:
        if self.fail is not None:
            raise self.fail
        self.created.append(order["order_id"])
        return f"SO-{len(self.created):05d}"


@pytest.fixture
def state():
    erp = FakeErp()
    org_settings = InMemoryOrgSettings()
    org_settings.set_erp("org-a", "fake", "account-1", "key-1")
    return SimpleNamespace(
        orders=SqlOrderStore(fresh_engine("sqlite://")),
        org_settings=org_settings,
        jobs=InMemoryJobQueue(),
        audit=InMemoryAuditLog(),
        master=InMemoryMasterStore(),
        erp=erp,
        erp_connector=lambda connection: erp if connection["kind"] else None,
    )


def _push(state, order_id: str) -> dict:
    job = state.jobs.enqueue("org-a", "push_order", {"order_id": order_id, "actor": "ann@a.test"})
    return build_handlers(state)["push_order"](job)


def test_an_approved_order_is_written_to_the_erp_and_keeps_its_reference(state) -> None:
    receipt = state.orders.submit(erp_order())

    result = _push(state, receipt.order_id)

    assert result == {"erp_ref": "SO-00001"}
    assert state.orders.get("org-a", receipt.order_id)["erp_ref"] == "SO-00001"
    (event,) = state.audit.list("org-a")
    assert (event.action, event.actor, event.target) == (
        "order.sent_to_erp",
        "ann@a.test",
        receipt.order_id,
    )


def test_running_the_job_again_never_writes_the_order_twice(state) -> None:
    receipt = state.orders.submit(erp_order())

    _push(state, receipt.order_id)
    again = _push(state, receipt.order_id)

    assert again == {"skipped": "already sent"}
    assert state.erp.created == [receipt.order_id]


def test_an_order_the_erp_refuses_fails_for_good_with_the_erps_own_words(state) -> None:
    receipt = state.orders.submit(erp_order())
    state.erp.fail = ErpRejected("customer C001 is on stop credit")

    with pytest.raises(PermanentFailure):
        _push(state, receipt.order_id)

    assert state.orders.get("org-a", receipt.order_id)["erp_error"] == (
        "customer C001 is on stop credit"
    )


def test_an_erp_that_cannot_be_reached_is_tried_again(state) -> None:
    receipt = state.orders.submit(erp_order())
    state.erp.fail = ConnectionError("timed out")

    with pytest.raises(ConnectionError):  # not a permanent failure: the queue retries
        _push(state, receipt.order_id)
    assert "timed out" in state.orders.get("org-a", receipt.order_id)["erp_error"]

    state.erp.fail = None
    assert _push(state, receipt.order_id) == {"erp_ref": "SO-00001"}
    assert state.orders.get("org-a", receipt.order_id)["erp_error"] is None


def test_an_order_replaced_by_a_correction_is_not_sent(state) -> None:
    first = state.orders.submit(erp_order())
    state.orders.submit(erp_order(amends=first.order_id))

    assert _push(state, first.order_id) == {"skipped": "no longer the order to send"}
    assert state.erp.created == []


def test_without_a_connection_the_send_fails_for_good(state) -> None:
    receipt = state.orders.submit(erp_order())
    state.org_settings.set_erp("org-a", "", "", "")

    with pytest.raises(PermanentFailure):
        _push(state, receipt.order_id)


def test_a_sync_brings_in_the_erps_products_and_customers(state) -> None:
    master = state.master
    master.upsert_products("org-a", [MasterProduct("OLD-1", "Discontinued", "each")])
    master.upsert_customers("org-a", [MasterCustomer("C001", "Acme", ("orders@acme.test",))])
    job = state.jobs.enqueue("org-a", "sync_master", {"actor": "ann@a.test"})

    result = build_handlers(state)["sync_master"](job)

    assert result == {"products": 1, "customers": 1, "deactivated": 1}
    assert [p.sku for p in master.list_products("org-a")] == ["BRK-20"]
    acme = master.get_customer("org-a", "C001")
    # the ERP's name wins; an address learned from an approval is kept
    assert (acme.name, set(acme.senders)) == (
        "Acme Electrical",
        {"orders@acme.test", "accounts@acme.test"},
    )


# --- review findings ----------------------------------------------------


def test_a_send_whose_outcome_is_unknown_keeps_a_correction_and_the_csv_away(state) -> None:
    """The request timed out: the order may be in the ERP. A correction must
    not go there as a second order, nor the order out again in a CSV."""
    first = state.orders.submit(erp_order())
    state.erp.fail = ConnectionError("timed out")
    with pytest.raises(ConnectionError):
        _push(state, first.order_id)

    state.orders.submit(erp_order(amends=first.order_id))

    assert len(state.orders.changed("org-a")) == 1
    assert state.orders.create_batch("org-a", "generic", "ann@a.test") is None
    assert [o["order_id"] for o in state.orders.waiting("org-a")] == [first.order_id]


def test_an_order_the_erp_refused_can_still_go_out_as_csv(state) -> None:
    first = state.orders.submit(erp_order())
    state.erp.fail = ErpRejected("no such customer")
    with pytest.raises(PermanentFailure):
        _push(state, first.order_id)

    assert state.orders.create_batch("org-a", "generic", "ann@a.test")["order_count"] == 1


def test_a_sync_that_returns_no_products_changes_nothing(state) -> None:
    state.master.upsert_products("org-a", [MasterProduct("OLD-1", "Still sold", "each")])
    state.erp.products = lambda: []
    job = state.jobs.enqueue("org-a", "sync_master", {"actor": "ann@a.test"})

    with pytest.raises(PermanentFailure):
        build_handlers(state)["sync_master"](job)

    assert [p.sku for p in state.master.list_products("org-a")] == ["OLD-1"]


def test_a_sync_keeps_the_quantity_limits_set_by_hand(state) -> None:
    state.master.upsert_products("org-a", [MasterProduct("BRK-20", "Old name", "each", 5, 200)])
    job = state.jobs.enqueue("org-a", "sync_master", {"actor": "ann@a.test"})

    build_handlers(state)["sync_master"](job)

    kept = state.master.get_product("org-a", "BRK-20")
    assert (kept.name, kept.moq, kept.max_qty) == ("20A breaker", 5, 200)


def test_an_address_two_customers_share_identifies_neither(state) -> None:
    state.erp.customers = lambda: [
        MasterCustomer("C001", "Acme North", ("accounts@acme.test", "north@acme.test")),
        MasterCustomer("C002", "Acme South", ("accounts@acme.test",)),
    ]
    job = state.jobs.enqueue("org-a", "sync_master", {"actor": "ann@a.test"})

    build_handlers(state)["sync_master"](job)

    assert state.master.get_customer("org-a", "C001").senders == ("north@acme.test",)
    assert state.master.get_customer("org-a", "C002").senders == ()

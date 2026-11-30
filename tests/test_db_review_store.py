"""One contract for every ReviewStore: in-memory, SQLite, and Postgres when
TEST_DATABASE_URL is set. The SQL store is only correct if it is
indistinguishable from the in-memory one the API tests were written against.
"""

import os
import threading

import pytest
from db_backends import fresh_engine, sql_urls

from order_desk.api.review_store import InMemoryReviewStore
from order_desk.db.engine import make_engine
from order_desk.db.models import Base
from order_desk.db.review_store import SqlReviewStore
from order_desk.review.priority import FieldFlag, ReviewItem, ReviewStatus


def _item(item_id: str, org_id: str = "org-a", priority: float = 1.0) -> ReviewItem:
    return ReviewItem(
        id=item_id,
        subject=f"subject {item_id}",
        body="body",
        extraction={"customer_po_text": "PO-1", "line_items": [{"quantity": 3}]},
        field_flags=[
            FieldFlag(
                path="customer_po_text",
                raw_confidence=0.88,
                calibrated_confidence=0.65,
                in_band=True,
            )
        ],
        asks=["an ask"],
        violations=["a violation"],
        priority=priority,
        org_id=org_id,
    )


def _memory(items):
    return InMemoryReviewStore(items)


def _sql(url: str):
    def build(items):
        store = SqlReviewStore(fresh_engine(url))
        for item in items:
            store.add_item(item)
        return store

    return build


SQL = [pytest.param(_sql(url), id=f"sql-{url.split(':')[0]}") for url in sql_urls()]
ALL = [pytest.param(_memory, id="memory"), *SQL]


@pytest.mark.parametrize("make", ALL)
def test_list_orders_by_priority_then_id(make) -> None:
    store = make([_item("b", priority=1.0), _item("a", priority=1.0), _item("c", priority=9.0)])
    assert [it.id for it in store.list_items()] == ["c", "a", "b"]


@pytest.mark.parametrize("make", ALL)
def test_list_filters_by_org(make) -> None:
    store = make([_item("a1", "org-a"), _item("b1", "org-b")])
    assert [it.id for it in store.list_items(org_id="org-a")] == ["a1"]
    assert len(store.list_items()) == 2
    assert store.list_items(org_id="org-new") == []


@pytest.mark.parametrize("make", ALL)
def test_item_round_trips_every_field(make) -> None:
    original = _item("x", "org-a", priority=5.0)
    got = make([original]).get_item("x")
    assert got == original


@pytest.mark.parametrize("make", ALL)
def test_cross_org_item_is_indistinguishable_from_missing(make) -> None:
    store = make([_item("b1", "org-b")])
    assert store.get_item("b1", org_id="org-a") is None
    assert store.get_item("nope") is None
    assert store.submit_review("b1", ReviewStatus.APPROVED, {}, org_id="org-a") is None
    assert store.get_item("b1").status == ReviewStatus.PENDING


@pytest.mark.parametrize("make", ALL)
def test_edit_records_edits(make) -> None:
    store = make([_item("x")])
    returned = store.submit_review("x", ReviewStatus.EDITED, {"buyer_name_text": "Dana"})
    assert returned.status == ReviewStatus.EDITED
    stored = store.get_item("x")
    assert stored.status == ReviewStatus.EDITED
    assert stored.edits == {"buyer_name_text": "Dana"}


@pytest.mark.parametrize("make", ALL)
def test_approve_after_edit_keeps_the_corrections(make) -> None:
    store = make([_item("x")])
    store.submit_review("x", ReviewStatus.EDITED, {"buyer_name_text": "Dana"})
    store.submit_review("x", ReviewStatus.APPROVED, {})
    stored = store.get_item("x")
    assert stored.status == ReviewStatus.APPROVED
    assert stored.edits == {"buyer_name_text": "Dana"}


@pytest.mark.parametrize("make", ALL)
def test_edit_that_changes_nothing_is_an_approval(make) -> None:
    store = make([_item("x")])
    store.submit_review("x", ReviewStatus.EDITED, {})
    assert store.get_item("x").status == ReviewStatus.APPROVED


@pytest.mark.parametrize("make", ALL)
def test_reject_clears_corrections(make) -> None:
    store = make([_item("x")])
    store.submit_review("x", ReviewStatus.EDITED, {"buyer_name_text": "Dana"})
    store.submit_review("x", ReviewStatus.REJECTED, {})
    stored = store.get_item("x")
    assert stored.status == ReviewStatus.REJECTED
    assert stored.edits == {}


@pytest.mark.parametrize("make", ALL)
def test_fulfillment_round_trips(make) -> None:
    store = make([_item("x")])
    receipt = {"submitted": True, "order_id": "ORD-1", "for_edits": {}, "amends": None}
    store.record_fulfillment("x", receipt)
    assert store.get_item("x").fulfillment == receipt


@pytest.mark.parametrize("make", ALL)
def test_legacy_receipt_is_stamped_on_the_way_in(make) -> None:
    """A receipt from before for_edits existed covers the edits it arrives
    with. No store may hold an unstamped one, or new corrections on that item
    could never be told apart from the ones already sent."""
    legacy = _item("x")
    legacy.edits = {"buyer_name_text": "Dana"}
    legacy.fulfillment = {"submitted": True, "order_id": "ORD-OLD"}
    store = make([])
    store.add_item(legacy)
    assert store.get_item("x").fulfillment["for_edits"] == {"buyer_name_text": "Dana"}


@pytest.mark.parametrize("make", ALL)
def test_delete_removes_the_item(make) -> None:
    store = make([_item("x"), _item("y")])
    store.delete_item("x")
    store.delete_item("never-existed")  # deleting nothing is not an error
    assert [it.id for it in store.list_items()] == ["y"]


@pytest.mark.parametrize("url", sql_urls())
def test_state_survives_a_new_store_on_the_same_database(url: str) -> None:
    engine = fresh_engine(url)
    first = SqlReviewStore(engine)
    first.add_item(_item("x"))
    first.submit_review("x", ReviewStatus.EDITED, {"buyer_name_text": "Dana"})
    assert SqlReviewStore(engine).get_item("x").edits == {"buyer_name_text": "Dana"}


def _concurrent_engines(tmp_path):
    """Engines with a real connection pool: one connection per thread."""
    engine = make_engine(f"sqlite:///{tmp_path / 'concurrent.db'}")
    Base.metadata.create_all(engine)
    engines = [engine]
    if os.environ.get("TEST_DATABASE_URL"):
        engines.append(fresh_engine(os.environ["TEST_DATABASE_URL"]))
    return engines


def test_concurrent_reviews_on_different_items_both_persist(tmp_path) -> None:
    """The JSON store rewrote the whole file per review, so two reviewers
    acting at once could erase each other. Every decision must land."""
    for engine in _concurrent_engines(tmp_path):
        store = SqlReviewStore(engine)
        ids = [f"item-{i}" for i in range(8)]
        for item_id in ids:
            store.add_item(_item(item_id))

        start = threading.Barrier(len(ids))

        def review(item_id: str, store=store, start=start) -> None:
            start.wait()
            store.submit_review(item_id, ReviewStatus.APPROVED, {})

        threads = [threading.Thread(target=review, args=(i,)) for i in ids]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        statuses = {it.id: it.status for it in store.list_items()}
        assert statuses == dict.fromkeys(ids, ReviewStatus.APPROVED)

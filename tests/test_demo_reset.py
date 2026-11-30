"""Resetting the demo on a database: seed exceptions back to pristine, demo
accounts present, everything else left alone."""

from pathlib import Path

import pytest
from db_backends import fresh_engine, sql_urls

from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.api.users import authenticate
from order_desk.db.demo import reset_demo
from order_desk.db.review_store import SqlReviewStore
from order_desk.db.users import SqlUserStore
from order_desk.review.priority import ReviewItem, ReviewStatus

SEED = Path("data/review_queue.seed.json")


@pytest.fixture(params=sql_urls(), ids=lambda url: url.split(":")[0])
def engine(request):
    return fresh_engine(request.param)


def _live_item() -> ReviewItem:
    return ReviewItem(
        id="EXC-AB12CD",
        subject="live",
        body="body",
        extraction=None,
        field_flags=[],
        asks=[],
        violations=[],
        priority=0.0,
        org_id="org-b",
    )


def test_reset_loads_the_committed_seed(engine) -> None:
    assert reset_demo(engine, SEED) == 66

    items = SqlReviewStore(engine).list_items(DEMO_ORG_ID)
    assert len(items) == 66
    assert {item.status for item in items} == {ReviewStatus.PENDING}


def test_reset_undoes_reviews_of_seed_items(engine) -> None:
    reset_demo(engine, SEED)
    store = SqlReviewStore(engine)
    store.submit_review("EXC-0000", ReviewStatus.EDITED, {"customer_po_text": "PO-9"})
    store.record_fulfillment("EXC-0000", {"submitted": True, "order_id": "ORD-1"})

    reset_demo(engine, SEED)

    item = store.get_item("EXC-0000")
    assert item.status == ReviewStatus.PENDING
    assert item.edits == {}
    assert item.fulfillment is None


def test_reset_leaves_items_outside_the_seed_alone(engine) -> None:
    store = SqlReviewStore(engine)
    store.add_item(_live_item())

    reset_demo(engine, SEED)

    assert store.get_item("EXC-AB12CD", "org-b") is not None


def test_reset_makes_the_demo_accounts_sign_in(engine) -> None:
    reset_demo(engine, SEED)
    reset_demo(engine, SEED)  # a second reset must not trip over existing accounts

    users = SqlUserStore(engine)
    admin = authenticate(users, "demo-admin@order-desk.test", "demo1234")
    assert (admin.org_id, admin.role) == (DEMO_ORG_ID, "admin")
    assert [u.role for u in users.list_org(DEMO_ORG_ID)] == ["admin", "reviewer"]

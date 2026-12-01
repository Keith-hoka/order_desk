"""How long a customer's messages are kept, and taking an org's data out."""

import base64
from datetime import UTC, datetime, timedelta

import pytest
from db_backends import fresh_engine, sql_urls
from sqlalchemy import text

from order_desk.api.master import MasterProduct
from order_desk.db.job_queue import SqlJobQueue
from order_desk.db.master import SqlMasterStore
from order_desk.db.retention import REMOVED, delete_org, export_org, sweep
from order_desk.db.review_store import SqlReviewStore
from order_desk.review.priority import ReviewItem, ReviewStatus

RAW = b"Subject: tape\r\nFrom: dana@acme.test\r\n\r\n20 rolls to 19 Example Rd, call 0400 000 000"
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture(params=sql_urls(), ids=lambda url: url.split(":")[0])
def engine(request):
    return fresh_engine(request.param)


def _item(engine, item_id: str, org_id: str, status: ReviewStatus, days_old: int) -> str:
    """A stored message with its review item, last touched `days_old` days ago."""
    queue = SqlJobQueue(engine)
    job = queue.enqueue_email(org_id, f"<{item_id}@x.test>", "webhook", RAW, "hook")
    inbound_id = job.payload["inbound_id"]
    extraction = {"customer_po_text": "PO-1", "line_items": []}
    store = SqlReviewStore(engine)
    store.add_item(
        ReviewItem(item_id, "tape", RAW.decode(), extraction, [], [], [], 1.0, status=status,
                   org_id=org_id, inbound_id=inbound_id,
                   documents=[{"index": 0, "filename": "po.pdf"}])
    )  # fmt: skip
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE review_items SET updated_at = :at WHERE id = :id"),
            {"at": NOW - timedelta(days=days_old), "id": item_id},
        )
    return inbound_id


def test_a_decided_orders_message_is_removed_after_the_retention_period(engine) -> None:
    old = _item(engine, "EXC-OLD", "org-a", ReviewStatus.APPROVED, days_old=100)
    recent = _item(engine, "EXC-NEW", "org-a", ReviewStatus.APPROVED, days_old=10)
    waiting = _item(engine, "EXC-WAIT", "org-a", ReviewStatus.PENDING, days_old=100)

    result = sweep(engine, days=90, now=NOW)

    queue, store = SqlJobQueue(engine), SqlReviewStore(engine)
    assert result == {"messages": 1}
    assert queue.get_email(old) is None
    gone = store.get_item("EXC-OLD")
    assert (gone.body, gone.documents, gone.inbound_id) == (REMOVED, [], None)
    assert gone.extraction["customer_po_text"] == "PO-1"  # the order itself is kept
    assert queue.get_email(recent) is not None and queue.get_email(waiting) is not None
    assert "0400 000 000" in store.get_item("EXC-WAIT").body  # undecided: never touched
    assert sweep(engine, days=90, now=NOW) == {"messages": 0}


def test_an_orgs_data_is_exported_whole_and_then_deleted_whole(engine) -> None:
    _item(engine, "EXC-A", "org-a", ReviewStatus.APPROVED, days_old=1)
    _item(engine, "EXC-B", "org-b", ReviewStatus.APPROVED, days_old=1)
    master = SqlMasterStore(engine)
    master.upsert_products("org-a", [MasterProduct("BRK-20", "Breaker", "each")])
    master.learn_purchase("org-a", "C001", "BRK-20")

    exported = export_org(engine, "org-a")

    assert [row["id"] for row in exported["review_items"]] == ["EXC-A"]
    assert base64.b64decode(exported["inbound_emails"][0]["raw"]) == RAW
    assert exported["products"][0]["sku"] == "BRK-20" and len(exported["purchases"]) == 1

    removed = delete_org(engine, "org-a")

    assert removed["review_items"] == 1 and removed["inbound_emails"] == 1
    assert all(rows == [] for rows in export_org(engine, "org-a").values())
    assert len(export_org(engine, "org-b")["review_items"]) == 1


def test_the_worker_does_its_housekeeping_when_it_starts_and_not_every_loop() -> None:
    import threading
    from types import SimpleNamespace

    from order_desk.jobs.queue import InMemoryJobQueue
    from order_desk.jobs.worker import Worker

    stop, calls = threading.Event(), []

    def housekeeping() -> None:
        calls.append(1)
        if len(calls) > 1:
            stop.set()

    queue = InMemoryJobQueue()
    real_claim = queue.claim
    loops = []

    def claim():
        loops.append(1)
        if len(loops) >= 3:
            stop.set()
        return real_claim()

    queue.claim = claim
    Worker(SimpleNamespace(jobs=queue), {}, poll_interval=0.0, hourly=housekeeping).run_forever(
        stop
    )

    assert (len(calls), len(loops)) == (1, 3)


def test_the_app_sweeps_only_when_a_retention_period_is_set(tmp_path) -> None:
    from order_desk.api.app import create_app
    from order_desk.api.config import Settings

    base = {"adapter_model": "x", "vllm_base_url": "", "vllm_api_key": "", "jwt_secret": "s" * 40,
            "database_url": f"sqlite:///{tmp_path / 'a.db'}"}  # fmt: skip
    kept_forever = create_app(Settings(**base))
    swept = create_app(Settings(**base, retain_messages_days=90))

    assert kept_forever.state.worker.hourly is None
    assert swept.state.worker.hourly() == {"messages": 0}


def test_an_export_holds_no_credentials(engine) -> None:
    from order_desk.api.users import (
        InMemoryUserStore,  # noqa: F401
        register,
    )
    from order_desk.db.crypto import SecretBox
    from order_desk.db.org_settings import SqlOrgSettings
    from order_desk.db.users import SqlUserStore

    register(SqlUserStore(engine), "ann@a.test", "password-1", "org-a", "admin")
    settings = SqlOrgSettings(engine, SecretBox("k"))
    settings.set_erp("org-a", "unleashed", "api-id-1", "the-erp-key")
    settings.set_inbound_token_hash("org-a", "a" * 64)

    exported = export_org(engine, "org-a")

    (user,), (org,) = exported["users"], exported["org_settings"]
    assert user["email"] == "ann@a.test" and org["erp_account"] == "api-id-1"
    secrets = [user["password_hash"], org["erp_key_enc"], org["inbound_token_hash"],
               org["mailbox_password_enc"], org["slack_webhook_url_enc"]]  # fmt: skip
    assert set(secrets) == {"[not exported]"}

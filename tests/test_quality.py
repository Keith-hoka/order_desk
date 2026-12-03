"""What the people reviewing had to do, week by week: the system's real score."""

from datetime import UTC, datetime

from builders import ADMIN, REVIEWER, auth, make_client, order_item

from order_desk.api.audit_log import AuditEvent
from order_desk.review.quality import weekly


def approved(at: str, item_id: str) -> AuditEvent:
    return AuditEvent(
        datetime.fromisoformat(at).replace(tzinfo=UTC), "org-a", "ann", "review.approved", item_id
    )


def test_each_week_says_how_much_a_person_had_to_do() -> None:
    clean = order_item("EXC-1")
    picked = order_item("EXC-2")
    picked.picks = {"customer": None, "lines": {"0": "CTN-SM-001"}}
    edited = order_item("EXC-3")
    edited.edits = {"customer_po_text": "PO-2", "line_items.0.quantity": "40"}
    items = {i.id: i for i in (clean, picked, edited)}
    events = [
        approved("2026-11-24T02:00:00", "EXC-1"),  # a Tuesday
        approved("2026-11-26T02:00:00", "EXC-2"),
        approved("2026-11-27T02:00:00", "EXC-2"),  # approved again after a correction: once
        approved("2026-12-01T02:00:00", "EXC-3"),
        approved("2026-12-01T03:00:00", "EXC-GONE"),  # deleted since
        AuditEvent(
            datetime(2026, 12, 1, 4, tzinfo=UTC), "org-a", "hook", "item.extraction_failed", "EXC-9"
        ),
    ]

    weeks = weekly(events, items.get)

    assert weeks == [
        {"week": "2026-11-30", "orders": 1, "untouched": 0, "lines": 1, "lines_picked": 0,
         "fields_corrected": 2, "unread": 1},
        {"week": "2026-11-23", "orders": 2, "untouched": 1, "lines": 2, "lines_picked": 1,
         "fields_corrected": 0, "unread": 0},
    ]  # fmt: skip


def test_the_quality_page_is_the_orgs_own_and_for_its_admins() -> None:
    client = make_client([order_item("EXC-1")])
    client.post(
        "/exceptions/EXC-1/review", headers=auth(), json={"action": "approved", "edits": {}}
    )

    mine = client.get("/org/quality", headers=auth(ADMIN))

    assert mine.status_code == 200
    (week,) = mine.json()
    # the test item's customer was picked by hand, so the order was not untouched
    assert (week["orders"], week["untouched"], week["lines"]) == (1, 0, 1)
    assert client.get("/org/quality", headers=auth(ADMIN, org_id="org-b")).json() == []
    assert client.get("/org/quality", headers=auth(REVIEWER)).status_code == 403

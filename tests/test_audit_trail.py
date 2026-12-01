"""The audit trail: every state-changing action, attributable."""

from datetime import datetime

import pytest
from builders import ADMIN, REVIEWER, auth, make_client, order_item, with_fulfillment
from db_backends import fresh_engine, sql_urls

from order_desk.api.audit_log import InMemoryAuditLog
from order_desk.db.audit_log import SqlAuditLog

# --- the log itself: one contract for every implementation ---


def _sql(url: str):
    return lambda: SqlAuditLog(fresh_engine(url))


LOGS = [
    pytest.param(InMemoryAuditLog, id="memory"),
    *[pytest.param(_sql(url), id=f"sql-{url.split(':')[0]}") for url in sql_urls()],
]


@pytest.mark.parametrize("make", LOGS)
def test_events_list_newest_first(make) -> None:
    log = make()
    log.record("org-a", "ann@a.test", "review.approved", "EXC-1", {"order_id": "ORD-1"})
    log.record("org-a", "bob@a.test", "item.deleted", "EXC-2")
    events = log.list("org-a")
    assert [e.action for e in events] == ["item.deleted", "review.approved"]
    first = events[1]
    assert first.actor == "ann@a.test"
    assert first.target == "EXC-1"
    assert first.detail == {"order_id": "ORD-1"}
    assert isinstance(first.at, datetime)
    assert first.at.tzinfo is not None


@pytest.mark.parametrize("make", LOGS)
def test_events_are_per_org(make) -> None:
    log = make()
    log.record("org-a", "ann@a.test", "item.deleted", "EXC-1")
    assert log.list("org-b") == []


@pytest.mark.parametrize("make", LOGS)
def test_list_honours_the_limit(make) -> None:
    log = make()
    for i in range(5):
        log.record("org-a", "ann@a.test", "item.deleted", f"EXC-{i}")
    assert [e.target for e in log.list("org-a", limit=2)] == ["EXC-4", "EXC-3"]


# --- what the API records ---


def _events(client, **kw) -> list[dict]:
    resp = client.get("/org/audit", headers=auth(ADMIN, **kw))
    assert resp.status_code == 200
    return resp.json()


def test_approval_is_recorded_with_actor_and_order() -> None:
    client = with_fulfillment(make_client([order_item("EXC-1")]))
    client.post(
        "/exceptions/EXC-1/review",
        headers=auth(sub="ann@a.test"),
        json={"action": "approved", "edits": {}},
    )
    event = _events(client)[0]
    assert event["action"] == "review.approved"
    assert event["actor"] == "ann@a.test"
    assert event["target"] == "EXC-1"
    assert event["detail"]["order_id"] == "ORD-TEST-1"
    assert event["detail"]["submitted"] is True


def test_receipt_names_who_sent_the_order() -> None:
    client = with_fulfillment(make_client([order_item("EXC-1")]))
    resp = client.post(
        "/exceptions/EXC-1/review",
        headers=auth(sub="ann@a.test"),
        json={"action": "approved", "edits": {}},
    )
    assert resp.json()["fulfillment"]["by"] == "ann@a.test"
    stored = client.get("/exceptions/EXC-1", headers=auth()).json()
    assert stored["fulfillment"]["by"] == "ann@a.test"


def test_edit_is_recorded_with_the_fields_touched() -> None:
    client = make_client([order_item("EXC-1")])
    client.post(
        "/exceptions/EXC-1/review",
        headers=auth(sub="ann@a.test"),
        json={"action": "edited", "edits": {"buyer_name_text": "Dee", "notes": "x"}},
    )
    event = _events(client)[0]
    assert event["action"] == "review.edited"
    assert event["detail"]["fields"] == ["buyer_name_text", "notes"]


def test_rejection_is_recorded() -> None:
    client = make_client([order_item("EXC-1")])
    client.post(
        "/exceptions/EXC-1/review", headers=auth(), json={"action": "rejected", "edits": {}}
    )
    assert _events(client)[0]["action"] == "review.rejected"


def test_blocked_approval_records_nothing() -> None:
    """A 422 changed no state, so there is nothing to attribute."""
    item = order_item("EXC-1")
    item.extraction["line_items"][0]["quantity"] = None
    client = make_client([item])
    resp = client.post(
        "/exceptions/EXC-1/review", headers=auth(), json={"action": "approved", "edits": {}}
    )
    assert resp.status_code == 422
    assert _events(client) == []


def test_delete_is_recorded() -> None:
    client = make_client([order_item("EXC-AB12CD")])
    client.delete("/exceptions/EXC-AB12CD", headers=auth(sub="ann@a.test"))
    event = _events(client)[0]
    assert event["action"] == "item.deleted"
    assert event["target"] == "EXC-AB12CD"
    assert event["actor"] == "ann@a.test"


def test_settings_changes_are_recorded_without_their_secrets() -> None:
    client = make_client()
    admin = auth(ADMIN, sub="boss@a.test")
    client.put(
        "/org/slack-webhook",
        headers=admin,
        json={"url": "https://hooks.slack.com/services/T0/B0/sekrit-hook"},
    )
    client.put(
        "/org/mailbox",
        headers=admin,
        json={"host": "imap.x.com", "address": "a@x.com", "password": "sekrit-pw"},
    )
    client.put("/org/slack-webhook", headers=admin, json={"url": ""})
    client.put("/org/mailbox", headers=admin, json={"host": "", "address": "", "password": ""})

    events = _events(client)
    assert [e["action"] for e in reversed(events)] == [
        "settings.webhook.set",
        "settings.mailbox.set",
        "settings.webhook.cleared",
        "settings.mailbox.cleared",
    ]
    assert all(e["actor"] == "boss@a.test" for e in events)
    assert "sekrit" not in str(events)
    mailbox_set = events[2]
    assert mailbox_set["detail"] == {"host": "imap.x.com", "address": "a@x.com"}


def test_audit_trail_is_admin_only() -> None:
    client = make_client()
    assert client.get("/org/audit", headers=auth(REVIEWER)).status_code == 403


def test_audit_trail_is_scoped_to_the_callers_org() -> None:
    """An admin of one org must not read another org's trail."""
    client = make_client([order_item("EXC-AB12CD", org_id="org-a")])
    client.delete("/exceptions/EXC-AB12CD", headers=auth(org_id="org-a"))
    assert len(_events(client, org_id="org-a")) == 1
    assert _events(client, org_id="org-b") == []

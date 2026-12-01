"""What the worker does for each kind of job."""

import imaplib
import re
from types import SimpleNamespace

import pytest
from builders import FakeExtractor, FakeImap

from order_desk.api.audit_log import InMemoryAuditLog
from order_desk.api.config import Settings
from order_desk.api.master import InMemoryMasterStore
from order_desk.api.org_settings import InMemoryOrgSettings
from order_desk.api.review_store import InMemoryReviewStore
from order_desk.api.users import InMemoryUserStore
from order_desk.jobs.handlers import build_handlers, live_item_id
from order_desk.jobs.queue import InMemoryJobQueue

RAW = b"Subject: tape\r\nFrom: c@x.com\r\nMessage-ID: <t1@x.com>\r\n\r\n20 rolls please"


@pytest.fixture
def state(monkeypatch):
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeImap)
    FakeImap.seen.clear()
    org_settings = InMemoryOrgSettings()
    org_settings.set_mailbox("org-a", "imap.a.test", "orders@a.test", "app-pw")
    return SimpleNamespace(
        live_extractor=FakeExtractor(),
        review_store=InMemoryReviewStore([]),
        jobs=InMemoryJobQueue(),
        audit=InMemoryAuditLog(),
        master=InMemoryMasterStore(),
        users=InMemoryUserStore(),
        org_settings=org_settings,
        settings=Settings(adapter_model="x", vllm_base_url="", vllm_api_key="", jwt_secret=""),
    )


def _run(state, job):
    return build_handlers(state)[job.kind](job)


def test_live_item_id_is_derived_from_the_job() -> None:
    item_id = live_item_id("0123456789abcdef0123456789abcdef")

    assert item_id == "EXC-0123456789AB"
    assert not re.fullmatch(r"EXC-\d{4}", item_id)


def test_extract_email_lands_the_item_in_the_jobs_org(state) -> None:
    job = state.jobs.enqueue(
        "org-a", "extract_email", {"subject": "s", "body": "b", "actor": "ann@a.test"}
    )

    result = _run(state, job)

    item = state.review_store.get_item(result["item_id"], "org-a")
    assert (item.id, item.subject, item.body) == (live_item_id(job.id), "s", "b")


def test_extract_email_from_the_inbox_uses_the_raw_message(state) -> None:
    job = state.jobs.enqueue_email("org-a", "<t1@x.com>", "imap", RAW, "ann@a.test")

    result = _run(state, job)

    assert state.review_store.get_item(result["item_id"]).subject == "tape"


def test_rerunning_an_extract_job_does_not_duplicate_the_item(state) -> None:
    job = state.jobs.enqueue_email("org-a", "<t1@x.com>", "imap", RAW, "ann@a.test")

    first = _run(state, job)
    second = _run(state, job)

    assert first == second
    assert state.live_extractor.calls == 1
    assert len(state.review_store.list_items()) == 1


def test_extract_email_audits_who_asked(state) -> None:
    job = state.jobs.enqueue_email("org-a", "<t1@x.com>", "webhook", RAW, "inbound-webhook")

    result = _run(state, job)

    event = state.audit.list("org-a")[0]
    assert (event.actor, event.action, event.target) == (
        "inbound-webhook",
        "item.extracted",
        result["item_id"],
    )
    assert event.detail == {"source": "webhook"}


def test_a_pasted_email_is_audited_as_a_paste(state) -> None:
    job = state.jobs.enqueue("org-a", "extract_email", {"subject": "s", "body": "b", "actor": "a"})

    _run(state, job)

    assert state.audit.list("org-a")[0].detail == {"source": "paste"}


def test_extract_email_without_an_extractor_fails_clearly(state) -> None:
    state.live_extractor = None
    job = state.jobs.enqueue("org-a", "extract_email", {"subject": "s", "body": "b", "actor": "a"})

    with pytest.raises(RuntimeError, match="live extraction not configured"):
        _run(state, job)


def test_pull_mailbox_queues_one_extraction_per_message(state) -> None:
    job = state.jobs.enqueue("org-a", "pull_mailbox", {"mailbox": "org", "actor": "ann@a.test"})

    result = _run(state, job)

    assert result == {"fetched": 2, "queued": 2, "duplicates": 0}
    assert ("login", "orders@a.test", "app-pw") in FakeImap.seen
    queued = [j for j in state.jobs.list_recent("org-a") if j.kind == "extract_email"]
    assert len(queued) == 2
    assert {j.payload["actor"] for j in queued} == {"ann@a.test"}


def test_pull_mailbox_skips_messages_already_received(state) -> None:
    payload = {"mailbox": "org", "actor": "ann@a.test"}
    _run(state, state.jobs.enqueue("org-a", "pull_mailbox", payload))

    again = _run(state, state.jobs.enqueue("org-a", "pull_mailbox", payload))

    assert again == {"fetched": 2, "queued": 0, "duplicates": 2}


def test_pull_mailbox_audits_the_pull(state) -> None:
    job = state.jobs.enqueue("org-a", "pull_mailbox", {"mailbox": "org", "actor": "ann@a.test"})

    _run(state, job)

    event = state.audit.list("org-a")[0]
    assert (event.actor, event.action) == ("ann@a.test", "mailbox.pulled")
    assert event.detail == {
        "address": "orders@a.test",
        "fetched": 2,
        "queued": 2,
        "duplicates": 0,
    }


def test_pull_mailbox_fails_when_the_mailbox_is_gone(state) -> None:
    state.org_settings.set_mailbox("org-a", "", "", "")
    job = state.jobs.enqueue("org-a", "pull_mailbox", {"mailbox": "org", "actor": "a"})

    with pytest.raises(LookupError, match="no mailbox configured"):
        _run(state, job)


def test_pull_mailbox_can_use_the_servers_mailbox(state) -> None:
    state.settings = Settings(
        adapter_model="x",
        vllm_base_url="",
        vllm_api_key="",
        jwt_secret="",
        imap_host="imap.server.test",
        imap_username="shared@server.test",
        imap_password="server-pw",
    )
    job = state.jobs.enqueue("org-demo", "pull_mailbox", {"mailbox": "server", "actor": "a"})
    other = state.jobs.enqueue("org-b", "pull_mailbox", {"mailbox": "server", "actor": "a"})

    _run(state, job)

    assert ("login", "shared@server.test", "server-pw") in FakeImap.seen
    with pytest.raises(LookupError):
        _run(state, other)


def test_pull_mailbox_stores_each_message_byte_for_byte(state) -> None:
    job = state.jobs.enqueue("org-a", "pull_mailbox", {"mailbox": "org", "actor": "a"})

    _run(state, job)

    queued = [j for j in state.jobs.list_recent("org-a") if j.kind == "extract_email"]
    stored = {state.jobs.get_email(j.payload["inbound_id"]).raw for j in queued}
    assert stored == {FakeImap.message(b"1"), FakeImap.message(b"2")}

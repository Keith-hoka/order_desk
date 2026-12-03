"""What the worker does for each kind of job."""

import imaplib
import re
from types import SimpleNamespace

import pytest
from builders import FakeExtractor, FakeImap

from order_desk.api.audit_log import InMemoryAuditLog
from order_desk.api.config import Settings
from order_desk.api.master import InMemoryMasterStore
from order_desk.api.metering import InMemoryMeteringStore
from order_desk.api.org_settings import InMemoryOrgSettings
from order_desk.api.review_store import InMemoryReviewStore
from order_desk.api.users import InMemoryUserStore
from order_desk.fulfillment.notify import MockNotifier
from order_desk.jobs.handlers import build_handlers, live_item_id
from order_desk.jobs.queue import InMemoryJobQueue, PermanentFailure
from order_desk.review.priority import ReviewStatus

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
        metering=InMemoryMeteringStore(),
        notifier=MockNotifier(),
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


# --- what a month may cost, and what a failure leaves behind ----------------


def _limited(state, limit: int) -> None:
    state.settings = Settings(
        adapter_model="x", vllm_base_url="", vllm_api_key="", jwt_secret="",
        monthly_read_limit=limit,
    )  # fmt: skip


def test_every_message_the_model_reads_is_counted(state) -> None:
    for n in range(3):
        raw = RAW.replace(b"t1@", f"t{n}@".encode())
        _run(state, state.jobs.enqueue_email("org-a", f"<t{n}@x.com>", "webhook", raw, "hook"))

    assert state.metering.usage("org-a").extractions == 3
    assert state.metering.usage("org-b").extractions == 0


def test_past_the_months_limit_nothing_more_is_sent_to_the_model(state) -> None:
    """A forwarding loop, or a stranger with the webhook address, stops
    costing money at the limit."""
    _limited(state, 2)
    jobs = [
        state.jobs.enqueue(
            "org-a", "extract_email", {"subject": f"s{n}", "body": "b", "actor": "a"}
        )
        for n in range(3)
    ]
    _run(state, jobs[0])
    _run(state, jobs[1])

    with pytest.raises(PermanentFailure, match="limit of 2"):
        _run(state, jobs[2])

    assert state.live_extractor.calls == 2


def test_a_message_that_could_not_be_read_waits_in_the_queue_for_a_person(state) -> None:
    """The order must not be lost because the model was: the message is put
    in front of a reviewer, who can key it by hand."""
    _limited(state, 1)
    _run(
        state,
        state.jobs.enqueue("org-a", "extract_email", {"subject": "s", "body": "b", "actor": "a"}),
    )
    job = state.jobs.enqueue_email("org-a", "<t1@x.com>", "webhook", RAW, "inbound-webhook")

    with pytest.raises(PermanentFailure):
        _run(state, job)

    item = state.review_store.get_item(live_item_id(job.id), "org-a")
    assert (item.subject, item.extraction, item.inbound_id) == (
        "tape",
        None,
        job.payload["inbound_id"],
    )
    assert "20 rolls please" in item.body
    (flag,) = item.checks
    assert (flag["code"], flag["params"]["job_id"]) == ("extraction_failed", job.id)
    assert "limit of 1" in flag["params"]["reason"]
    assert item.priority >= 10
    assert state.audit.list("org-a")[0].action == "item.extraction_failed"
    (told,) = state.notifier.sent
    assert "tape" in told.text and "limit of 1" in told.text


def test_a_passing_failure_leaves_nothing_until_the_last_attempt(state) -> None:
    state.live_extractor.extract = lambda *a, **k: (_ for _ in ()).throw(TimeoutError("slow"))
    job = state.jobs.enqueue("org-a", "extract_email", {"subject": "s", "body": "b", "actor": "a"})
    job.attempts = 1

    with pytest.raises(TimeoutError):
        _run(state, job)
    assert state.review_store.list_items("org-a") == []

    job.attempts = job.max_attempts
    with pytest.raises(TimeoutError):
        _run(state, job)
    (item,) = state.review_store.list_items("org-a")
    assert item.checks[0]["params"]["reason"] == "TimeoutError: slow"


def test_reading_it_again_replaces_the_placeholder_unless_someone_started_on_it(state) -> None:
    _limited(state, 1)
    _run(
        state,
        state.jobs.enqueue("org-a", "extract_email", {"subject": "x", "body": "b", "actor": "a"}),
    )
    job = state.jobs.enqueue("org-a", "extract_email", {"subject": "s", "body": "b", "actor": "a"})
    with pytest.raises(PermanentFailure):
        _run(state, job)

    _limited(state, 0)  # the limit is lifted
    _run(state, job)

    item = state.review_store.get_item(live_item_id(job.id), "org-a")
    assert item.checks == [] and state.live_extractor.calls == 2

    # a second message fails the same way, and this time a person starts keying
    _limited(state, 2)
    other = state.jobs.enqueue(
        "org-a", "extract_email", {"subject": "o", "body": "b", "actor": "a"}
    )
    with pytest.raises(PermanentFailure):
        _run(state, other)
    state.review_store.submit_review(
        live_item_id(other.id), ReviewStatus.EDITED, {"customer_po_text": "PO-1"}, org_id="org-a"
    )
    _limited(state, 0)
    _run(state, other)

    kept = state.review_store.get_item(live_item_id(other.id), "org-a")
    assert kept.edits == {"customer_po_text": "PO-1"} and state.live_extractor.calls == 2


# --- review findings ---


def test_the_placeholder_is_already_there_while_the_last_attempt_runs(state) -> None:
    """A worker killed in the middle of its last attempt runs no error
    handling at all: the message must be in the queue before that attempt."""
    seen = []
    real = state.live_extractor.extract

    def watching(subject, body, item_id, **kwargs):
        seen.append(state.review_store.get_item(item_id))
        return real(subject, body, item_id, **kwargs)

    state.live_extractor.extract = watching
    job = state.jobs.enqueue("org-a", "extract_email", {"subject": "s", "body": "b", "actor": "a"})
    job.attempts = job.max_attempts

    _run(state, job)

    assert seen[0] is not None and seen[0].checks[0]["code"] == "extraction_failed"
    assert state.review_store.get_item(live_item_id(job.id), "org-a").checks == []


def test_reading_again_keeps_the_placeholder_until_the_read_succeeds(state) -> None:
    _limited(state, 1)
    _run(
        state,
        state.jobs.enqueue("org-a", "extract_email", {"subject": "x", "body": "b", "actor": "a"}),
    )
    job = state.jobs.enqueue("org-a", "extract_email", {"subject": "s", "body": "b", "actor": "a"})
    with pytest.raises(PermanentFailure):
        _run(state, job)
    _limited(state, 0)
    state.live_extractor.extract = lambda *a, **k: (_ for _ in ()).throw(TimeoutError("slow"))
    job.attempts = 1

    with pytest.raises(TimeoutError):
        _run(state, job)

    kept = state.review_store.get_item(live_item_id(job.id), "org-a")
    assert kept is not None and kept.checks[0]["code"] == "extraction_failed"


def test_a_read_that_never_happened_does_not_count_against_the_month(state) -> None:
    state.live_extractor.extract = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down"))
    job = state.jobs.enqueue("org-a", "extract_email", {"subject": "s", "body": "b", "actor": "a"})
    job.attempts = 1

    with pytest.raises(ConnectionError):
        _run(state, job)

    assert state.metering.usage("org-a").extractions == 0

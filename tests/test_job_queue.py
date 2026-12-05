"""One contract for every JobQueue: in-memory, SQLite, and Postgres when
TEST_DATABASE_URL is set."""

import threading
from datetime import UTC, datetime, timedelta

import pytest
from db_backends import fresh_engine, sql_urls

from order_desk.db.engine import make_engine
from order_desk.db.job_queue import SqlJobQueue
from order_desk.db.models import Base
from order_desk.jobs.queue import (
    FAILED,
    MAX_ATTEMPTS,
    QUEUED,
    RUNNING,
    SUCCEEDED,
    InMemoryJobQueue,
    backoff,
    live_item_id,
)

# not valid UTF-8: a GBK body sent 8-bit, as Chinese mail clients do
RAW_BYTES = b"Subject: hi\r\n\r\n" + "胶带".encode("gbk")

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta) -> None:
        self.now += timedelta(**delta)


def _memory(clock):
    return InMemoryJobQueue(clock)


def _sql(url: str):
    return lambda clock: SqlJobQueue(fresh_engine(url), clock)


ALL = [
    pytest.param(_memory, id="memory"),
    *[pytest.param(_sql(url), id=f"sql-{url.split(':')[0]}") for url in sql_urls()],
]


@pytest.fixture(params=ALL)
def queue(request):
    return request.param(FakeClock())


def test_claim_runs_oldest_ready_job_first(queue) -> None:
    first = queue.enqueue("org-a", "extract_email", {"n": 1})
    queue.clock.advance(seconds=1)
    queue.enqueue("org-a", "extract_email", {"n": 2})

    assert queue.claim().id == first.id


def test_claimed_job_is_running_and_counts_the_attempt(queue) -> None:
    queue.enqueue("org-a", "extract_email", {"n": 1})

    job = queue.claim()

    assert (job.status, job.attempts, job.locked_at) == (RUNNING, 1, T0)
    assert job.payload == {"n": 1}
    assert queue.claim() is None


def test_nothing_to_claim_when_queue_is_empty(queue) -> None:
    assert queue.claim() is None


def test_succeed_records_result_and_finish_time(queue) -> None:
    queue.enqueue("org-a", "extract_email", {})
    job = queue.claim()
    queue.clock.advance(seconds=5)

    queue.succeed(job.id, {"item_id": "EXC-1"})

    done = queue.list_recent("org-a")[0]
    assert (done.status, done.result) == (SUCCEEDED, {"item_id": "EXC-1"})
    assert done.finished_at == T0 + timedelta(seconds=5)


def test_failure_requeues_with_backoff(queue) -> None:
    queue.enqueue("org-a", "extract_email", {})
    job = queue.claim()
    queue.fail(job.id, "boom")

    waiting = queue.list_recent("org-a")[0]
    assert (waiting.status, waiting.last_error) == (QUEUED, "boom")
    queue.clock.advance(seconds=29)
    assert queue.claim() is None
    queue.clock.advance(seconds=1)
    again = queue.claim()
    assert again.id == job.id

    queue.fail(again.id, "boom again")
    queue.clock.advance(seconds=59)
    assert queue.claim() is None
    queue.clock.advance(seconds=1)
    assert queue.claim().attempts == 3


def test_job_fails_for_good_after_max_attempts(queue) -> None:
    queue.enqueue("org-a", "extract_email", {})
    for _ in range(MAX_ATTEMPTS):
        job = queue.claim()
        queue.fail(job.id, "still broken")
        queue.clock.advance(minutes=10)

    dead = queue.list_recent("org-a")[0]
    assert (dead.status, dead.last_error, dead.attempts) == (FAILED, "still broken", MAX_ATTEMPTS)
    assert dead.finished_at is not None
    assert queue.claim() is None


def test_retries_outlast_a_short_upstream_outage() -> None:
    """A failed extraction is not retried by a later pull (the email is
    already received), so the retries themselves must span an outage."""
    waited = sum((backoff(n) for n in range(1, MAX_ATTEMPTS)), timedelta())
    assert waited >= timedelta(minutes=15)


def test_stalled_job_is_reclaimed(queue) -> None:
    queue.enqueue("org-a", "extract_email", {})
    queue.claim()
    queue.clock.advance(minutes=14)
    assert queue.reclaim_stalled(timedelta(minutes=15)) == 0
    queue.clock.advance(minutes=2)

    assert queue.reclaim_stalled(timedelta(minutes=15)) == 1
    assert queue.claim().attempts == 2


def test_stalled_job_out_of_attempts_fails(queue) -> None:
    queue.enqueue("org-a", "extract_email", {})
    for _ in range(MAX_ATTEMPTS):
        queue.claim()
        queue.clock.advance(minutes=16)
        queue.reclaim_stalled(timedelta(minutes=15))

    dead = queue.list_recent("org-a")[0]
    assert dead.status == FAILED
    assert "worker" in dead.last_error


QUARTER = timedelta(minutes=15)


def test_an_idle_queue_is_not_stalled(queue) -> None:
    assert queue.stalled_since(QUARTER) is None


def test_work_nobody_takes_stalls_the_queue(queue) -> None:
    queue.enqueue("org-a", "extract_email", {})
    queue.clock.advance(minutes=14)
    assert queue.stalled_since(QUARTER) is None
    queue.clock.advance(minutes=2)

    assert queue.stalled_since(QUARTER) == T0


def test_a_backlog_behind_a_running_job_is_not_stalled(queue) -> None:
    queue.enqueue("org-a", "extract_email", {"n": 1})
    queue.enqueue("org-a", "extract_email", {"n": 2})
    queue.clock.advance(minutes=20)

    queue.claim()

    assert queue.stalled_since(QUARTER) is None


def test_a_backlog_behind_a_job_just_finished_is_not_stalled(queue) -> None:
    queue.enqueue("org-a", "extract_email", {"n": 1})
    queue.enqueue("org-a", "extract_email", {"n": 2})
    queue.clock.advance(minutes=20)

    queue.succeed(queue.claim().id, {})

    assert queue.stalled_since(QUARTER) is None


def test_work_waiting_behind_a_worker_that_died_stalls_the_queue(queue) -> None:
    queue.enqueue("org-a", "extract_email", {"n": 1})
    queue.claim()  # the worker dies holding this one
    queue.clock.advance(minutes=1)
    queue.enqueue("org-a", "extract_email", {"n": 2})
    queue.clock.advance(minutes=16)

    assert queue.stalled_since(QUARTER) == T0 + timedelta(minutes=1)


def test_list_recent_is_newest_first_and_org_scoped(queue) -> None:
    old = queue.enqueue("org-a", "extract_email", {})
    queue.clock.advance(seconds=1)
    new = queue.enqueue("org-a", "pull_mailbox", {})
    queue.enqueue("org-b", "extract_email", {})

    assert [j.id for j in queue.list_recent("org-a")] == [new.id, old.id]
    assert [j.id for j in queue.list_recent("org-a", limit=1)] == [new.id]


def test_enqueue_email_stores_the_message_and_queues_extraction(queue) -> None:
    job = queue.enqueue_email("org-a", "<m1@x>", "imap", RAW_BYTES, "ann@a.test")

    assert (job.kind, job.org_id, job.status) == ("extract_email", "org-a", QUEUED)
    assert job.payload["actor"] == "ann@a.test"
    email = queue.get_email(job.payload["inbound_id"])
    assert (email.org_id, email.message_id, email.source) == ("org-a", "<m1@x>", "imap")
    assert email.raw == RAW_BYTES  # the original bytes, not a decoded copy


def test_an_email_received_twice_is_queued_once(queue) -> None:
    queue.enqueue_email("org-a", "<m1@x>", "imap", b"raw", "ann@a.test")

    assert queue.enqueue_email("org-a", "<m1@x>", "webhook", b"raw", "inbound-webhook") is None
    assert len(queue.list_recent("org-a")) == 1


def test_same_message_id_in_two_orgs_is_two_emails(queue) -> None:
    assert queue.enqueue_email("org-a", "<m1@x>", "imap", b"raw", "a") is not None
    assert queue.enqueue_email("org-b", "<m1@x>", "imap", b"raw", "b") is not None


def test_unknown_email_is_none(queue) -> None:
    assert queue.get_email("nope") is None


@pytest.mark.parametrize("backend", ["memory", "sqlite", "postgres"])
def test_concurrent_claims_never_share_a_job(backend, tmp_path) -> None:
    if backend == "memory":
        queue = InMemoryJobQueue()
    elif backend == "sqlite":
        engine = make_engine(f"sqlite:///{tmp_path / 'queue.db'}")
        Base.metadata.create_all(engine)
        queue = SqlJobQueue(engine)
    else:
        urls = [u for u in sql_urls() if not u.startswith("sqlite")]
        if not urls:
            pytest.skip("TEST_DATABASE_URL not set")
        queue = SqlJobQueue(fresh_engine(urls[0]))
    for n in range(40):
        queue.enqueue("org-a", "extract_email", {"n": n})

    claimed: list[str] = []

    def work() -> None:
        while (job := queue.claim()) is not None:
            claimed.append(job.id)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(claimed) == 40
    assert len(set(claimed)) == 40


def test_a_final_failure_fails_at_once(queue) -> None:
    queue.enqueue("org-a", "extract_email", {})
    job = queue.claim()

    queue.fail(job.id, "cannot succeed", final=True)

    dead = queue.list_recent("org-a")[0]
    assert (dead.status, dead.attempts, dead.last_error) == (FAILED, 1, "cannot succeed")
    assert dead.finished_at is not None and queue.claim() is None


def test_received_times_come_without_the_messages(queue) -> None:
    first = queue.enqueue_email("org-a", "<m1@x>", "imap", b"raw", "a")
    queue.clock.advance(seconds=5)
    second = queue.enqueue_email("org-a", "<m2@x>", "imap", b"raw", "a")
    ids = [first.payload["inbound_id"], second.payload["inbound_id"], "missing"]

    times = queue.received_times(ids)

    assert times == {ids[0]: T0, ids[1]: T0 + timedelta(seconds=5)}


def test_a_failed_job_can_be_put_back_by_its_own_org(queue) -> None:
    job = queue.enqueue("org-a", "extract_email", {"subject": "s"})
    queue.claim()
    queue.fail(job.id, "boom", final=True)

    assert queue.requeue("org-b", job.id) is None  # another org's job
    again = queue.requeue("org-a", job.id)

    assert (again.status, again.attempts, again.finished_at) == (QUEUED, 0, None)
    assert queue.claim().id == job.id


def test_only_a_failed_job_is_put_back(queue) -> None:
    job = queue.enqueue("org-a", "extract_email", {"subject": "s"})

    assert queue.requeue("org-a", job.id) is None  # still waiting its turn
    assert queue.requeue("org-a", "no-such-job") is None


PASTED = {"subject": "tape", "body": "20 rolls to 19 Example Rd", "actor": "ann@a.test"}


def test_a_pasted_messages_text_is_taken_out_of_the_job_that_read_it(queue) -> None:
    job, other = (queue.enqueue("org-a", "extract_email", dict(PASTED)) for _ in range(2))
    queue.succeed(job.id, {})
    queue.succeed(other.id, {})

    queue.forget_pasted("org-b", live_item_id(job.id))  # not this org's item
    assert queue.get_job("org-a", job.id).payload == PASTED

    queue.forget_pasted("org-a", live_item_id(job.id))

    assert queue.get_job("org-a", job.id).payload == {"actor": "ann@a.test"}
    assert queue.get_job("org-a", other.id).payload == PASTED


def test_a_job_still_to_run_keeps_its_message(queue) -> None:
    job = queue.enqueue("org-a", "extract_email", dict(PASTED))

    queue.forget_pasted("org-a", live_item_id(job.id))

    assert queue.get_job("org-a", job.id).payload == PASTED


def test_a_failed_reads_text_is_given_up_too(queue) -> None:
    job = queue.enqueue("org-a", "extract_email", dict(PASTED))
    queue.fail(job.id, "the model's answer was cut off", final=True)

    queue.forget_pasted("org-a", live_item_id(job.id))

    assert queue.get_job("org-a", job.id).payload == {"actor": "ann@a.test"}

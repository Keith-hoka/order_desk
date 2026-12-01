"""The worker: claim a job, run its handler, record what happened."""

import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from order_desk.jobs.queue import FAILED, MAX_ATTEMPTS, QUEUED, SUCCEEDED, InMemoryJobQueue
from order_desk.jobs.worker import Worker


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def _worker(handlers, clock=None):
    state = SimpleNamespace(jobs=InMemoryJobQueue(clock) if clock else InMemoryJobQueue())
    return Worker(state, handlers, poll_interval=0.01), state.jobs


def _bad(job):
    raise ValueError("bad")


def test_run_once_runs_the_handler_and_records_its_result() -> None:
    worker, queue = _worker({"echo": lambda job: {"saw": job.payload["n"]}})
    queue.enqueue("org-a", "echo", {"n": 7})

    assert worker.run_once() is True

    job = queue.list_recent("org-a")[0]
    assert (job.status, job.result) == (SUCCEEDED, {"saw": 7})


def test_run_once_is_false_when_idle() -> None:
    worker, _ = _worker({})
    assert worker.run_once() is False


def test_a_raising_handler_requeues_the_job_with_its_error() -> None:
    worker, queue = _worker({"bad": _bad})
    queue.enqueue("org-a", "bad", {})

    worker.run_once()

    job = queue.list_recent("org-a")[0]
    assert (job.status, job.last_error) == (QUEUED, "ValueError: bad")


def test_a_job_that_keeps_failing_ends_failed() -> None:
    clock = FakeClock()
    worker, queue = _worker({"bad": _bad}, clock)
    queue.enqueue("org-a", "bad", {})

    for _ in range(MAX_ATTEMPTS):
        worker.run_once()
        clock.now += timedelta(minutes=10)

    assert queue.list_recent("org-a")[0].status == FAILED
    assert worker.run_once() is False


def test_unknown_kind_fails_the_job_not_the_worker() -> None:
    worker, queue = _worker({})
    queue.enqueue("org-a", "mystery", {})

    assert worker.run_once() is True
    assert "mystery" in queue.list_recent("org-a")[0].last_error


def test_run_forever_drains_then_stops_on_the_event() -> None:
    worker, queue = _worker({"echo": lambda job: {}})
    for _ in range(MAX_ATTEMPTS):
        queue.enqueue("org-a", "echo", {})
    stop = threading.Event()
    thread = threading.Thread(target=worker.run_forever, args=(stop,))
    thread.start()
    while any(j.status != SUCCEEDED for j in queue.list_recent("org-a")):
        stop.wait(0.01)
    stop.set()
    thread.join(timeout=2)

    assert not thread.is_alive()


def test_run_forever_reclaims_a_stalled_job() -> None:
    clock = FakeClock()
    worker, queue = _worker({"echo": lambda job: {}}, clock)
    queue.enqueue("org-a", "echo", {})
    queue.claim()  # a worker took it and died
    clock.now += timedelta(minutes=16)
    stop = threading.Event()
    thread = threading.Thread(target=worker.run_forever, args=(stop,))
    thread.start()
    while queue.list_recent("org-a")[0].status != SUCCEEDED:
        stop.wait(0.01)
    stop.set()
    thread.join(timeout=2)

    assert queue.list_recent("org-a")[0].attempts == 2


class _FlakyQueue(InMemoryJobQueue):
    """A queue whose database drops out for one call."""

    def __init__(self) -> None:
        super().__init__()
        self.outages = 1

    def claim(self):
        if self.outages:
            self.outages -= 1
            raise ConnectionError("database went away")
        return super().claim()


def test_run_forever_survives_a_queue_outage() -> None:
    """One lost connection must not end the only worker the API has."""
    queue = _FlakyQueue()
    worker = Worker(SimpleNamespace(jobs=queue), {"echo": lambda job: {}}, poll_interval=0.01)
    queue.enqueue("org-a", "echo", {})
    stop = threading.Event()
    thread = threading.Thread(target=worker.run_forever, args=(stop,))
    thread.start()
    thread.join(timeout=0.5)  # returns early only if the loop died
    alive = thread.is_alive()
    stop.set()
    thread.join(timeout=2)

    assert alive
    assert queue.list_recent("org-a")[0].status == SUCCEEDED


def test_a_failure_that_cannot_succeed_is_not_retried() -> None:
    """A truncated or refused model answer costs the same again on every
    retry and ends the same way."""
    from order_desk.jobs.queue import PermanentFailure

    class Hopeless(PermanentFailure):
        pass

    def never(job):
        raise Hopeless("the model's answer was cut off")

    worker, queue = _worker({"never": never})
    queue.enqueue("org-a", "never", {})

    worker.run_once()

    job = queue.list_recent("org-a")[0]
    assert (job.status, job.attempts) == (FAILED, 1)
    assert "cut off" in job.last_error

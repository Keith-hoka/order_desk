"""The worker: claims one job at a time and runs its handler.

A handler that raises does not stop the worker: the error is recorded on the
job, which is retried later or failed for good by the queue's policy. Nor
does a queue that cannot be reached: the loop waits and tries again. A job
left running by a worker that died is put back after VISIBILITY_TIMEOUT.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import timedelta

import sentry_sdk
import structlog
from structlog.contextvars import bound_contextvars

from order_desk.jobs.queue import Job, PermanentFailure

# longer than any real job: the adapter can cold-start for minutes
VISIBILITY_TIMEOUT = timedelta(minutes=15)

Handler = Callable[[Job], dict]

log = structlog.get_logger()


class Worker:
    """`state` is whatever holds the queue as `.jobs` -- the app's state in
    the API -- read on every call, so swapping the queue is honoured."""

    def __init__(
        self,
        state,
        handlers: dict[str, Handler],
        poll_interval: float = 1.0,
        hourly: Callable[[], object] | None = None,
    ) -> None:
        self._state = state
        self._handlers = handlers
        self._poll_interval = poll_interval
        # housekeeping that is nobody's job in particular, e.g. the retention sweep
        self.hourly = hourly

    def run_once(self) -> bool:
        """Run one ready job; False when there was none."""
        queue = self._state.jobs
        job = queue.claim()
        if job is None:
            return False
        with bound_contextvars(job_id=job.id, org_id=job.org_id, kind=job.kind):
            try:
                result = self._handlers[job.kind](job)
            except Exception as exc:  # the worker must outlive every handler failure
                error = f"{type(exc).__name__}: {exc}"
                queue.fail(job.id, error, final=isinstance(exc, PermanentFailure))
                sentry_sdk.capture_exception(exc)
                log.warning("job.failed", attempt=job.attempts, error=error)
            else:
                queue.succeed(job.id, result)
                log.info("job.succeeded", attempt=job.attempts)
        return True

    def run_forever(self, stop: threading.Event) -> None:
        due = time.monotonic()
        while not stop.is_set():
            try:
                if self.hourly is not None and time.monotonic() >= due:
                    due = time.monotonic() + 3600
                    self.hourly()
                self._state.jobs.reclaim_stalled(VISIBILITY_TIMEOUT)
                ran = self.run_once()
            except Exception as exc:  # the queue itself failed (database away): try again
                sentry_sdk.capture_exception(exc)
                log.error("worker.queue_error", error=f"{type(exc).__name__}: {exc}")
                ran = False
            if not ran:
                stop.wait(self._poll_interval)

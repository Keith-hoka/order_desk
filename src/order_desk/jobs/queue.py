"""The job queue (Phase 12.2): work that outlives the request that asked for it.

A job is claimed by one worker, run, and either finished or put back with a
growing delay until it runs out of attempts. An inbound email is stored and
its extraction queued in one step, keyed by (org, message id), so a message
delivered twice is extracted once.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol

QUEUED, RUNNING, SUCCEEDED, FAILED = "queued", "running", "succeeded", "failed"
# a failed extraction is not picked up again by a later pull (its email is
# already received), so the retries must outlast a short upstream outage:
# 30 s, 1, 2, 4, 8 minutes -- a quarter of an hour in all
MAX_ATTEMPTS = 6
BACKOFF_BASE = timedelta(seconds=30)
STALLED = "the worker stopped while running it"


class PermanentFailure(Exception):
    """A failure that would repeat exactly: retrying costs the same again and
    ends the same way, so the job fails at once."""


def utcnow() -> datetime:
    return datetime.now(UTC)


def backoff(attempts: int) -> timedelta:
    """How long a job waits after its `attempts`-th failure: 30 s, 60 s, ..."""
    return BACKOFF_BASE * 2 ** (attempts - 1)


@dataclass
class Job:
    id: str
    org_id: str
    kind: str  # "extract_email" | "pull_mailbox"
    payload: dict
    status: str
    attempts: int
    max_attempts: int
    run_after: datetime
    locked_at: datetime | None
    last_error: str | None
    result: dict | None
    created_at: datetime
    finished_at: datetime | None


def live_item_id(job_id: str) -> str:
    """The review item a job produces. Twelve hex digits, so it can neither
    collide in practice nor look like a seed id (EXC- plus four digits)."""
    return f"EXC-{job_id[:12].upper()}"


def without_message(payload: dict) -> dict:
    """What the job of a pasted message still carries once its text is given up."""
    return {key: value for key, value in payload.items() if key not in ("subject", "body")}


@dataclass(frozen=True)
class InboundEmail:
    id: str
    org_id: str
    message_id: str
    source: str  # "imap" | "webhook"
    # the message exactly as it arrived: attachments and non-UTF-8 text intact
    raw: bytes
    received_at: datetime | None = None


class JobQueue(Protocol):
    def enqueue(self, org_id: str, kind: str, payload: dict) -> Job: ...
    def enqueue_email(
        self, org_id: str, message_id: str, source: str, raw: bytes, actor: str
    ) -> Job | None:
        """Store the message and queue its extraction; None when this org
        already received that message id."""
        ...

    def get_email(self, inbound_id: str) -> InboundEmail | None: ...
    def delete_email(self, inbound_id: str) -> None: ...
    def forget_pasted(self, org_id: str, item_id: str) -> None:
        """Take a pasted message's text out of the job that read it: there
        is no stored email to delete. A job still to run keeps its message."""
        ...

    def claim(self) -> Job | None: ...
    def succeed(self, job_id: str, result: dict) -> None: ...
    def fail(self, job_id: str, error: str, final: bool = False) -> None:
        """Retry later, or fail for good when `final` or out of attempts."""
        ...

    def received_times(self, inbound_ids: list[str]) -> dict[str, datetime]:
        """When each stored message arrived, without loading the messages."""
        ...

    def get_job(self, org_id: str, job_id: str) -> Job | None:
        """The org's job; None for another org's."""
        ...

    def requeue(self, org_id: str, job_id: str) -> Job | None:
        """Put the org's failed job back with its attempts restored; None
        when it is not theirs or has not failed."""
        ...

    def reclaim_stalled(self, timeout: timedelta) -> int: ...
    def stalled_since(self, patience: timedelta) -> datetime | None:
        """Since when work has waited while no job was started or finished
        for `patience`: nobody is working the queue. None while it moves."""
        ...

    def list_recent(self, org_id: str, limit: int = 20) -> list[Job]: ...
    def purge(self, org_id: str) -> None:
        """Remove the org's jobs and stored messages."""
        ...


def new_job(org_id: str, kind: str, payload: dict, now: datetime) -> Job:
    return Job(
        id=uuid.uuid4().hex,
        org_id=org_id,
        kind=kind,
        payload=payload,
        status=QUEUED,
        attempts=0,
        max_attempts=MAX_ATTEMPTS,
        run_after=now,
        locked_at=None,
        last_error=None,
        result=None,
        created_at=now,
        finished_at=None,
    )


def put_back(job: Job, now: datetime) -> None:
    """A failed job, as good as new: shared by every queue."""
    job.status, job.attempts, job.run_after, job.finished_at = QUEUED, 0, now, None


def settle_failure(job: Job, error: str, now: datetime, final: bool = False) -> None:
    """Retry later, or give up once the attempts are spent. Shared by every
    queue so the retry policy cannot drift between them."""
    job.last_error = error
    job.locked_at = None
    if final or job.attempts >= job.max_attempts:
        job.status = FAILED
        job.finished_at = now
    else:
        job.status = QUEUED
        job.run_after = now + backoff(job.attempts)


class InMemoryJobQueue:
    """The no-database queue: gone on restart, one lock around every method."""

    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._emails: dict[str, InboundEmail] = {}
        self._seen: set[tuple[str, str]] = set()

    def _add(self, org_id: str, kind: str, payload: dict) -> Job:
        job = new_job(org_id, kind, payload, self.clock())
        self._jobs[job.id] = job
        return replace(job)

    def enqueue(self, org_id: str, kind: str, payload: dict) -> Job:
        with self._lock:
            return self._add(org_id, kind, payload)

    def enqueue_email(
        self, org_id: str, message_id: str, source: str, raw: bytes, actor: str
    ) -> Job | None:
        with self._lock:
            if (org_id, message_id) in self._seen:
                return None
            self._seen.add((org_id, message_id))
            email = InboundEmail(uuid.uuid4().hex, org_id, message_id, source, raw, self.clock())
            self._emails[email.id] = email
            return self._add(org_id, "extract_email", {"inbound_id": email.id, "actor": actor})

    def get_email(self, inbound_id: str) -> InboundEmail | None:
        return self._emails.get(inbound_id)

    def delete_email(self, inbound_id: str) -> None:
        with self._lock:
            email = self._emails.pop(inbound_id, None)
            if email is not None:
                self._seen.discard((email.org_id, email.message_id))

    def forget_pasted(self, org_id: str, item_id: str) -> None:
        with self._lock:
            for job in self._jobs.values():
                mine = job.org_id == org_id and live_item_id(job.id) == item_id
                if mine and job.status in (SUCCEEDED, FAILED):
                    job.payload = without_message(job.payload)

    def claim(self) -> Job | None:
        with self._lock:
            now = self.clock()
            ready = [j for j in self._jobs.values() if j.status == QUEUED and j.run_after <= now]
            if not ready:
                return None
            job = min(ready, key=lambda j: (j.run_after, j.created_at))
            job.status = RUNNING
            job.locked_at = now
            job.attempts += 1
            return replace(job)

    def succeed(self, job_id: str, result: dict) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.status = SUCCEEDED
            job.result = result
            job.locked_at = None
            job.finished_at = self.clock()

    def fail(self, job_id: str, error: str, final: bool = False) -> None:
        with self._lock:
            settle_failure(self._jobs[job_id], error, self.clock(), final)

    def get_job(self, org_id: str, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return replace(job) if job is not None and job.org_id == org_id else None

    def requeue(self, org_id: str, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.org_id != org_id or job.status != FAILED:
                return None
            put_back(job, self.clock())
            return replace(job)

    def received_times(self, inbound_ids: list[str]) -> dict[str, datetime]:
        return {i: self._emails[i].received_at for i in inbound_ids if i in self._emails}

    def reclaim_stalled(self, timeout: timedelta) -> int:
        with self._lock:
            now = self.clock()
            stalled = [
                j
                for j in self._jobs.values()
                if j.status == RUNNING and j.locked_at <= now - timeout
            ]
            for job in stalled:
                settle_failure(job, STALLED, now)
                if job.status == QUEUED:
                    job.run_after = now  # the worker died; the job did not fail
            return len(stalled)

    def stalled_since(self, patience: timedelta) -> datetime | None:
        with self._lock:
            cutoff = self.clock() - patience
            jobs = self._jobs.values()
            waiting = [j.run_after for j in jobs if j.status == QUEUED and j.run_after <= cutoff]
            moving = any(
                moment is not None and moment > cutoff
                for j in jobs
                for moment in (j.locked_at, j.finished_at)
            )
            return min(waiting) if waiting and not moving else None

    def list_recent(self, org_id: str, limit: int = 20) -> list[Job]:
        with self._lock:
            jobs = [replace(j) for j in self._jobs.values() if j.org_id == org_id]
        return sorted(jobs, key=lambda j: j.created_at, reverse=True)[:limit]

    def purge(self, org_id: str) -> None:
        with self._lock:
            self._jobs = {k: j for k, j in self._jobs.items() if j.org_id != org_id}
            self._emails = {k: e for k, e in self._emails.items() if e.org_id != org_id}
            self._seen = {key for key in self._seen if key[0] != org_id}

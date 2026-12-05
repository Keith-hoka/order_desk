"""The job queue in the database.

A claim is one statement -- pick the oldest ready job and mark it running --
so two workers can never take the same job: Postgres skips rows another
worker has locked (FOR UPDATE SKIP LOCKED), and SQLite runs the statement
under its single write lock.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from order_desk.db.models import InboundEmailRow, JobRow
from order_desk.jobs.queue import (
    FAILED,
    QUEUED,
    RUNNING,
    STALLED,
    SUCCEEDED,
    InboundEmail,
    Job,
    new_job,
    put_back,
    settle_failure,
    utcnow,
    without_message,
)

FIELDS = (
    "id",
    "org_id",
    "kind",
    "payload",
    "status",
    "attempts",
    "max_attempts",
    "run_after",
    "locked_at",
    "last_error",
    "result",
    "created_at",
    "finished_at",
)


def _utc(value: datetime | None) -> datetime | None:
    """SQLite hands timestamps back naive; they were stored in UTC."""
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def _to_job(row: JobRow) -> Job:
    values = {name: getattr(row, name) for name in FIELDS}
    for name in ("run_after", "locked_at", "created_at", "finished_at"):
        values[name] = _utc(values[name])
    return Job(**values)


def _to_row(job: Job) -> JobRow:
    return JobRow(**{name: getattr(job, name) for name in FIELDS})


def _apply(row: JobRow, job: Job) -> None:
    for name in ("status", "attempts", "run_after", "locked_at", "last_error", "finished_at"):
        setattr(row, name, getattr(job, name))


def forget_pasted(session: Session, org_id: str, item_id: str) -> None:
    """Take a pasted message's text out of the finished job that read it.
    An item is named after its job (`live_item_id`): EXC- and the first
    twelve characters of the job's id."""
    stmt = select(JobRow).where(
        JobRow.org_id == org_id,
        JobRow.status.in_((SUCCEEDED, FAILED)),
        func.upper(func.substr(JobRow.id, 1, 12)) == item_id[4:],
    )
    for row in session.scalars(stmt):
        row.payload = without_message(row.payload)


class SqlJobQueue:
    def __init__(self, engine: Engine, clock: Callable[[], datetime] = utcnow) -> None:
        self._engine = engine
        self.clock = clock

    def enqueue(self, org_id: str, kind: str, payload: dict) -> Job:
        job = new_job(org_id, kind, payload, self.clock())
        with Session(self._engine) as session, session.begin():
            session.add(_to_row(job))
        return job

    def enqueue_email(
        self, org_id: str, message_id: str, source: str, raw: bytes, actor: str
    ) -> Job | None:
        """One transaction: an email is never stored without its job, which a
        later redelivery would then dedupe away."""
        email_id = uuid.uuid4().hex
        payload = {"inbound_id": email_id, "actor": actor}
        job = new_job(org_id, "extract_email", payload, self.clock())
        email = InboundEmailRow(
            id=email_id,
            org_id=org_id,
            message_id=message_id,
            source=source,
            raw=raw,
            received_at=self.clock(),
        )
        try:
            with Session(self._engine) as session, session.begin():
                session.add(email)
                session.flush()  # the unique key decides before the job is written
                session.add(_to_row(job))
        except IntegrityError:
            return None
        return job

    def get_email(self, inbound_id: str) -> InboundEmail | None:
        with Session(self._engine) as session:
            row = session.get(InboundEmailRow, inbound_id)
            if row is None:
                return None
            return InboundEmail(
                row.id, row.org_id, row.message_id, row.source, row.raw, _utc(row.received_at)
            )

    def delete_email(self, inbound_id: str) -> None:
        with Session(self._engine) as session, session.begin():
            row = session.get(InboundEmailRow, inbound_id)
            if row is not None:
                session.delete(row)

    def forget_pasted(self, org_id: str, item_id: str) -> None:
        with Session(self._engine) as session, session.begin():
            forget_pasted(session, org_id, item_id)

    def claim(self) -> Job | None:
        now = self.clock()
        oldest_ready = (
            select(JobRow.id)
            .where(JobRow.status == QUEUED, JobRow.run_after <= now)
            .order_by(JobRow.run_after, JobRow.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        stmt = (
            update(JobRow)
            .where(JobRow.id == oldest_ready)
            .values(status=RUNNING, locked_at=now, attempts=JobRow.attempts + 1)
            .returning(JobRow)
            .execution_options(synchronize_session=False)
        )
        with Session(self._engine) as session, session.begin():
            row = session.scalars(stmt).one_or_none()
            return _to_job(row) if row is not None else None

    def succeed(self, job_id: str, result: dict) -> None:
        with Session(self._engine) as session, session.begin():
            row = session.get(JobRow, job_id)
            row.status = SUCCEEDED
            row.result = result
            row.locked_at = None
            row.finished_at = self.clock()

    def received_times(self, inbound_ids: list[str]) -> dict[str, datetime]:
        stmt = select(InboundEmailRow.id, InboundEmailRow.received_at).where(
            InboundEmailRow.id.in_(inbound_ids)
        )
        with Session(self._engine) as session:
            return {row.id: _utc(row.received_at) for row in session.execute(stmt)}

    def fail(self, job_id: str, error: str, final: bool = False) -> None:
        with Session(self._engine) as session, session.begin():
            row = session.get(JobRow, job_id, with_for_update=True)
            job = _to_job(row)
            settle_failure(job, error, self.clock(), final)
            _apply(row, job)

    def get_job(self, org_id: str, job_id: str) -> Job | None:
        with Session(self._engine) as session:
            row = session.get(JobRow, job_id)
            return _to_job(row) if row is not None and row.org_id == org_id else None

    def requeue(self, org_id: str, job_id: str) -> Job | None:
        with Session(self._engine) as session, session.begin():
            row = session.get(JobRow, job_id, with_for_update=True)
            if row is None or row.org_id != org_id or row.status != FAILED:
                return None
            job = _to_job(row)
            put_back(job, self.clock())
            _apply(row, job)
            return job

    def reclaim_stalled(self, timeout: timedelta) -> int:
        now = self.clock()
        stmt = (
            select(JobRow)
            .where(JobRow.status == RUNNING, JobRow.locked_at <= now - timeout)
            .with_for_update(skip_locked=True)
        )
        with Session(self._engine) as session, session.begin():
            rows = session.scalars(stmt).all()
            for row in rows:
                job = _to_job(row)
                settle_failure(job, STALLED, now)
                if job.status == QUEUED:
                    job.run_after = now  # the worker died; the job did not fail
                _apply(row, job)
            return len(rows)

    def stalled_since(self, patience: timedelta) -> datetime | None:
        cutoff = self.clock() - patience
        waiting = select(func.min(JobRow.run_after)).where(
            JobRow.status == QUEUED, JobRow.run_after <= cutoff
        )
        moving = (
            select(JobRow.id)
            .where(or_(JobRow.locked_at > cutoff, JobRow.finished_at > cutoff))
            .limit(1)
        )
        with Session(self._engine) as session:
            since = session.scalar(waiting)
            if since is None or session.scalar(moving) is not None:
                return None
            return _utc(since)

    def list_recent(self, org_id: str, limit: int = 20) -> list[Job]:
        stmt = (
            select(JobRow)
            .where(JobRow.org_id == org_id)
            .order_by(JobRow.created_at.desc())
            .limit(limit)
        )
        with Session(self._engine) as session:
            return [_to_job(row) for row in session.scalars(stmt)]

    def purge(self, org_id: str) -> None:
        with Session(self._engine) as session, session.begin():
            for table in (JobRow, InboundEmailRow):
                session.execute(delete(table).where(table.org_id == org_id))

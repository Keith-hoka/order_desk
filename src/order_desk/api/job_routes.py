"""Jobs as their org sees them (Phase 12.2)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from order_desk.api.auth import Principal, require_auth
from order_desk.api.review_models import JobOut
from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.jobs.queue import FAILED, Job

jobs_router = APIRouter(prefix="/jobs")

MAX_LISTED = 100


def job_out(job: Job) -> JobOut:
    return JobOut(
        id=job.id,
        kind=job.kind,
        status=job.status,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        error=job.last_error,
        result=job.result,
        created_at=job.created_at,
        finished_at=job.finished_at,
    )


@jobs_router.get("", response_model=list[JobOut])
def list_jobs(
    request: Request,
    limit: int = 20,
    principal: Principal | None = Depends(require_auth),
) -> list[JobOut]:
    """The caller's org's most recent jobs, newest first."""
    org_id = principal.org_id if principal is not None and principal.org_id else DEMO_ORG_ID
    return [job_out(j) for j in request.app.state.jobs.list_recent(org_id, min(limit, MAX_LISTED))]


@jobs_router.post("/{job_id}/retry", response_model=JobOut, status_code=202)
def retry_job(
    job_id: str, request: Request, principal: Principal | None = Depends(require_auth)
) -> JobOut:
    """Put one of the org's failed jobs back in the queue. A message that
    could not be read is then read again, replacing its placeholder -- unless
    someone has already started keying it by hand."""
    org_id = principal.org_id if principal is not None and principal.org_id else DEMO_ORG_ID
    queue = request.app.state.jobs
    job = queue.get_job(org_id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such job")
    if job.status != FAILED or job.kind != "extract_email":
        # sending an order or syncing a master is run again from its own, admin-only place
        raise HTTPException(status_code=409, detail="only a failed read can be tried again")
    again = queue.requeue(org_id, job_id)
    if again is None:  # someone else put it back first
        raise HTTPException(status_code=409, detail="only a failed job can be tried again")
    actor = principal.sub if principal is not None else "anonymous"
    request.app.state.audit.record(org_id, actor, "job.retried", job_id, {"kind": job.kind})
    return job_out(again)

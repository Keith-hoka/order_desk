"""Jobs as their org sees them (Phase 12.2)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from order_desk.api.auth import Principal, require_auth
from order_desk.api.review_models import JobOut
from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.jobs.queue import Job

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

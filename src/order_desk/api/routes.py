"""Extraction endpoint (Phase 4). Backend client is injectable for testing."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from order_desk.api.auth import Principal, require_auth
from order_desk.api.backups import dump_is_recent, offsite_is_recent
from order_desk.api.models import ExtractMeta, ExtractRequest, ExtractResponse
from order_desk.api.quota import enforce_quota
from order_desk.api.rate_limit import enforce_rate_limit
from order_desk.api.tracing import NoopTracer, Tracer
from order_desk.baseline import parse_extraction
from order_desk.confidence import field_confidences, overall_confidence
from order_desk.extract_client import ExtractClient
from order_desk.jobs.worker import VISIBILITY_TIMEOUT

router = APIRouter()


def get_client(request: Request) -> ExtractClient:
    client = getattr(request.app.state, "extract_client", None)
    if client is None:
        raise HTTPException(status_code=503, detail="extraction backend not configured")
    return client


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _check(probe) -> str:
    """ "ok", or the name of what went wrong -- a probe reports, it never 500s."""
    try:
        probe()
    except Exception as exc:
        return type(exc).__name__
    return "ok"


def _ping_database(engine) -> None:
    with engine.connect() as conn:
        conn.exec_driver_sql("SELECT 1")


class QueueStalled(Exception):
    """Work is waiting and no job was started or finished for as long as a
    worker is given to finish one: no worker is running."""


def _queue_moves(jobs) -> None:
    if jobs.stalled_since(VISIBILITY_TIMEOUT) is not None:
        raise QueueStalled


def _backups(settings) -> dict[str, str]:
    """Checked where the dumps are kept; the copy off the machine only when
    one is set up."""
    if not settings.backup_dir:
        return {}
    checks = {"backup": _check(lambda: dump_is_recent(settings.backup_dir))}
    if settings.backup_remote:
        checks["offsite"] = _check(lambda: offsite_is_recent(settings.backup_dir))
    return checks


@router.get("/ready")
def ready(request: Request) -> dict:
    """Is the service doing its work: an extraction backend, a database that
    answers (when one is configured), a queue a worker is taking jobs from
    and, where dumps are kept, a backup from the last day. An outside monitor
    polls this. /health stays the liveness probe and checks nothing."""
    state = request.app.state
    backends = (getattr(state, name, None) for name in ("extract_client", "live_extractor"))
    if all(backend is None for backend in backends):
        raise HTTPException(status_code=503, detail="backend not configured")
    checks = {}
    engine = getattr(state, "db_engine", None)
    if engine is not None:
        checks["database"] = _check(lambda: _ping_database(engine))
    checks["queue"] = _check(lambda: _queue_moves(state.jobs))
    checks.update(_backups(state.settings))
    if any(result != "ok" for result in checks.values()):
        raise HTTPException(status_code=503, detail={"status": "not ready", "checks": checks})
    return {"status": "ready", "checks": checks}


@router.post("/extract", response_model=ExtractResponse)
def extract(
    request: Request,
    payload: ExtractRequest,
    client: ExtractClient = Depends(get_client),
    principal: Principal | None = Depends(require_auth),
    _rate: None = Depends(enforce_rate_limit),
    _quota: None = Depends(enforce_quota),
) -> ExtractResponse:
    result = client.extract(payload.subject, payload.body)
    parsed, repaired = parse_extraction(result.raw)
    if parsed is None:
        raise HTTPException(status_code=422, detail="model output failed strict extraction schema")
    confidences = field_confidences(result.raw, result.tokens, parsed)
    overall = overall_confidence(confidences)
    tracer: Tracer = getattr(request.app.state, "tracer", None) or NoopTracer()
    tracer.record_extraction(
        subject=payload.subject,
        body=payload.body,
        extraction=parsed.model_dump(),
        confidence=confidences,
        metadata={
            "model": result.model,
            "adapter": getattr(client, "model", result.model),
            "latency_s": result.latency_s,
            "parse_repaired": repaired,
            "overall_confidence": overall,
        },
    )
    if principal is not None and principal.org_id is not None:
        metering = getattr(request.app.state, "metering", None)
        if metering is not None:
            metering.record(
                principal.org_id,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
            )
    return ExtractResponse(
        extraction=parsed,
        confidence=confidences,
        meta=ExtractMeta(
            model=result.model,
            adapter=getattr(client, "model", result.model),
            latency_s=result.latency_s,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            parse_repaired=repaired,
            overall_confidence=overall,
        ),
    )

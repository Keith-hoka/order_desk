"""An org's connection to its own system (Phase 14): set it, test it, and
bring that system's products and customers in.

Admin only. The key is stored encrypted and never returned: what comes back
is enough to recognise the connection, nothing that would let anyone use it.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from order_desk.api.auth import Principal, require_auth
from order_desk.api.job_routes import job_out
from order_desk.api.review_models import JobOut
from order_desk.api.scopes import require_scope
from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.erp.base import KINDS

erp_router = APIRouter(prefix="/org/erp")
admin_only = require_scope("org:admin")


class ErpConnectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str  # all three empty disconnects
    account: str
    key: str


class ErpConnectionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configured: bool
    kind: str | None
    name: str | None
    account: str | None  # the key is never echoed back


class ErpCheck(BaseModel):
    ok: bool
    detail: str  # what the system answered, or why it could not be reached


def _org(principal: Principal | None) -> str:
    return principal.org_id if principal and principal.org_id else DEMO_ORG_ID


def _actor(principal: Principal | None) -> str:
    return principal.sub if principal is not None else "anonymous"


def _out(connection: dict) -> ErpConnectionOut:
    kind = connection["kind"]
    if not kind:
        return ErpConnectionOut(configured=False, kind=None, name=None, account=None)
    return ErpConnectionOut(
        configured=True, kind=kind, name=KINDS.get(kind, kind), account=connection["account"]
    )


def _connector(request: Request, org_id: str):
    state = request.app.state
    connector = state.erp_connector(state.org_settings.get_erp(org_id))
    if connector is None:
        raise HTTPException(status_code=409, detail="no ERP connection is set up")
    return connector


@erp_router.get("", response_model=ErpConnectionOut)
def get_connection(
    request: Request, principal: Principal | None = Depends(require_auth)
) -> ErpConnectionOut:
    return _out(request.app.state.org_settings.get_erp(_org(principal)))


@erp_router.put("", response_model=ErpConnectionOut)
def set_connection(
    req: ErpConnectionIn, request: Request, principal: Principal | None = Depends(admin_only)
) -> ErpConnectionOut:
    kind, account, key = req.kind.strip(), req.account.strip(), req.key.strip()
    if (kind or account or key) and not (kind and account and key):
        raise HTTPException(
            status_code=400, detail="the system, its id and its key are all required (or none)"
        )
    if kind and kind not in KINDS:
        raise HTTPException(status_code=400, detail=f"no connector for {kind}")
    state, org_id = request.app.state, _org(principal)
    state.org_settings.set_erp(org_id, kind, account, key)
    if kind:
        detail = {"kind": kind, "account": account}  # never the key
        state.audit.record(org_id, _actor(principal), "settings.erp.set", detail=detail)
    else:
        state.audit.record(org_id, _actor(principal), "settings.erp.cleared")
    return _out(state.org_settings.get_erp(org_id))


@erp_router.post("/test", response_model=ErpCheck)
def test_connection(
    request: Request, principal: Principal | None = Depends(admin_only)
) -> ErpCheck:
    """Ask the system whether it accepts the stored id and key."""
    connector = _connector(request, _org(principal))
    try:
        return ErpCheck(ok=True, detail=connector.check())
    except Exception as exc:  # refused or unreachable: either way, say what happened
        return ErpCheck(ok=False, detail=str(exc))


@erp_router.post("/sync", response_model=JobOut, status_code=202)
def sync_master(request: Request, principal: Principal | None = Depends(admin_only)) -> JobOut:
    """Queue bringing in the system's products and customers."""
    org_id = _org(principal)
    _connector(request, org_id)
    job = request.app.state.jobs.enqueue(org_id, "sync_master", {"actor": _actor(principal)})
    return job_out(job)


quality_router = APIRouter(prefix="/org/quality")

# enough events for well over a year of a small wholesaler's approvals
QUALITY_EVENTS = 20_000


@quality_router.get("")
def quality(request: Request, principal: Principal | None = Depends(admin_only)) -> list[dict]:
    """Week by week, how much of each approved order a person had to supply."""
    from order_desk.review.quality import weekly

    state, org_id = request.app.state, _org(principal)
    events = state.audit.list(org_id, QUALITY_EVENTS)
    return weekly(events, lambda item_id: state.review_store.get_item(item_id, org_id=org_id))

"""Export approved orders as a CSV the customer's system imports (Phase 13.4).

Admin only. An export takes every waiting order into a batch and marks them
exported, so nothing goes out twice; a batch can be downloaded again and is
the same file each time. Orders are kept in the database, so this needs one.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from order_desk.api.auth import Principal
from order_desk.api.scopes import require_scope
from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.export.profiles import load_profiles, render_csv

export_router = APIRouter(prefix="/export")
admin_only = require_scope("org:admin")


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: str


def _orders(request: Request):
    orders = getattr(request.app.state, "orders", None)
    if orders is None:
        raise HTTPException(status_code=503, detail="export needs a database (DATABASE_URL)")
    return orders


def _org(principal: Principal | None) -> str:
    return principal.org_id if principal and principal.org_id else DEMO_ORG_ID


def _actor(principal: Principal | None) -> str:
    return principal.sub if principal is not None else "anonymous"


@export_router.get("")
def export_state(request: Request, principal: Principal | None = Depends(admin_only)) -> dict:
    orders, org_id = _orders(request), _org(principal)
    profiles = [
        {"name": name, "label": p["label"], "document": p["document"], "note": p.get("note"),
         "source_url": p["source_url"], "read_on": p["read_on"]}
        for name, p in load_profiles().items()
    ]  # fmt: skip
    return {
        "profiles": profiles,
        "waiting": orders.waiting(org_id),
        "changed": orders.changed(org_id),
        "batches": orders.batches(org_id),
    }


@export_router.post("/batches", status_code=201)
def create_batch(
    req: BatchRequest, request: Request, principal: Principal | None = Depends(admin_only)
) -> dict:
    if req.profile not in load_profiles():
        raise HTTPException(status_code=400, detail=f"no export profile {req.profile}")
    batch = _orders(request).create_batch(_org(principal), req.profile, _actor(principal))
    if batch is None:
        raise HTTPException(status_code=409, detail="no orders are waiting to be exported")
    detail = {"profile": req.profile, "orders": batch["order_count"]}
    request.app.state.audit.record(
        _org(principal), _actor(principal), "export.batch.created", batch["id"], detail
    )
    return batch


@export_router.get("/batches/{batch_id}/csv")
def download_batch(
    batch_id: str, request: Request, principal: Principal | None = Depends(admin_only)
) -> Response:
    orders, org_id = _orders(request), _org(principal)
    batch = orders.get_batch(org_id, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="no such export batch")
    text = render_csv(load_profiles()[batch["profile"]], orders.batch_orders(org_id, batch_id))
    request.app.state.audit.record(
        org_id, _actor(principal), "export.batch.downloaded", batch_id, {}
    )
    filename = f"orders-{batch['created_at'][:10]}-{batch_id[:8]}.csv"
    return Response(
        content=text.encode("utf-8-sig"),  # the BOM is how Excel knows it is UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

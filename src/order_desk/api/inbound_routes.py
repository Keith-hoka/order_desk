"""Inbound email by webhook (Phase 12.3).

A mail provider POSTs each email to /inbound/{token}. There is no bearer
token: the path token is the credential and names the org. The email is
stored and queued in one step, keyed by its Message-ID, so a provider's
retry is answered as a duplicate and never extracted twice.

Status codes follow what Postmark documents: it retries anything but 200 and
stops on 403.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request

from order_desk.api.review_routes import hash_inbound_token
from order_desk.ingest.postmark import postmark_to_raw
from order_desk.ingest.standardize import message_key

inbound_router = APIRouter(prefix="/inbound")

# the size mail providers cap a message at, attachments included
MAX_INBOUND_BYTES = 25 * 1024 * 1024
WEBHOOK_ACTOR = "inbound-webhook"


def _raw_email(content_type: str, body: bytes) -> bytes:
    if content_type == "message/rfc822":
        if not body.strip():
            raise HTTPException(status_code=422, detail="empty message")
        return body  # stored as it arrived
    if content_type == "application/json":
        try:
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError("expected a JSON object")
            return postmark_to_raw(payload)
        except ValueError as exc:  # broken JSON, or JSON that is not an email
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    raise HTTPException(status_code=415, detail="send message/rfc822 or application/json")


async def _capped_body(request: Request) -> bytes:
    """The body, or 413: refused on its declared length before a byte is
    read, and cut off if it turns out longer than it claimed."""
    too_large = HTTPException(status_code=413, detail="message too large")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_INBOUND_BYTES:
        raise too_large
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_INBOUND_BYTES:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)


@inbound_router.post("/{token}")
async def receive_email(token: str, request: Request) -> dict:
    state = request.app.state
    org_id = state.org_settings.org_for_inbound_token_hash(hash_inbound_token(token))
    if org_id is None:
        raise HTTPException(status_code=403, detail="unknown inbound token")
    body = await _capped_body(request)
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    raw = _raw_email(content_type, body)
    job = state.jobs.enqueue_email(org_id, message_key(raw), "webhook", raw, WEBHOOK_ACTOR)
    if job is None:
        return {"status": "duplicate"}
    return {"status": "queued", "job_id": job.id}

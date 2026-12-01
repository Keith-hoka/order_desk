"""Logs, request context and error tracking (Phase 12.4).

Every log line is one JSON object. A request's lines carry its id, org and
actor; a job's carry its job id -- bound as context variables, so code that
logs does not pass them around. Nothing here logs a secret: the bearer token
is only read to name the caller, and the inbound webhook's token is masked
out of the path.
"""

from __future__ import annotations

import re
import sys
import time
import uuid
from typing import TextIO

import sentry_sdk
import structlog
from fastapi import HTTPException
from structlog.contextvars import bind_contextvars, clear_contextvars

from order_desk.api.auth import decode_token

log = structlog.get_logger()

# an id from outside goes into every line verbatim, so only plain ones pass
_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
_INBOUND_PATH = re.compile(r"^/inbound/.+")


def configure_logging(stream: TextIO | None = None) -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.PrintLoggerFactory(file=stream or sys.stdout),
        cache_logger_on_first_use=False,
    )


# what an error report may carry: the stack and the error, nothing a customer
# or a credential could be in
_SENTRY_COLLECTS = {
    "user_info": False,
    "http_bodies": [],  # request bodies carry passwords and mailbox secrets
    "stack_frame_variables": False,  # locals hold tokens and customer emails
    "database_query_data": False,
    "gen_ai": {"inputs": False, "outputs": False},
}


def scrub_event(event: dict, _hint: dict) -> dict:
    """Mask the inbound webhook's token, which is part of its URL."""
    request = event.get("request") or {}
    if "url" in request:
        request["url"] = re.sub(r"/inbound/[^/?#]+", "/inbound/[token]", request["url"])
    return event


def init_sentry(dsn: str, transport=None) -> bool:
    """Send unhandled errors to Sentry when a DSN is configured."""
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        data_collection=_SENTRY_COLLECTS,
        max_request_body_size="never",
        before_send=scrub_event,
        transport=transport,
    )
    return True


def safe_path(path: str) -> str:
    """The inbound webhook's path is its credential; log the route, not it."""
    return "/inbound/[token]" if _INBOUND_PATH.match(path) else path


def _request_id(headers: dict[bytes, bytes]) -> str:
    supplied = headers.get(b"x-request-id", b"").decode("latin-1")
    return supplied if _SAFE_REQUEST_ID.fullmatch(supplied) else uuid.uuid4().hex


def _caller(scope, headers: dict[bytes, bytes]) -> dict[str, str]:
    """Who is asking, read from the bearer token; empty when it is missing or
    invalid -- the route's own dependency is what refuses the request."""
    secret = getattr(scope["app"].state, "jwt_secret", "")
    scheme, _, token = headers.get(b"authorization", b"").decode("latin-1").partition(" ")
    if not secret or scheme.lower() != "bearer":
        return {}
    try:
        principal = decode_token(
            secret, token, getattr(scope["app"].state, "jwt_secret_previous", "")
        )
    except HTTPException:
        return {}
    caller = {"actor": principal.sub}
    if principal.org_id:
        caller["org_id"] = principal.org_id
    return caller


class RequestContext:
    """ASGI middleware: bind the request's context, log one line when it ends.

    The context is bound before the app runs so it reaches the threads that
    run the routes; bindings made inside a route's dependency would not come
    back out.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        request_id = _request_id(headers)
        clear_contextvars()
        bind_contextvars(request_id=request_id, **_caller(scope, headers))
        status = 500
        started = time.perf_counter()

        async def send_with_id(message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [*message["headers"], (b"x-request-id", request_id.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            log.info(
                "request",
                method=scope["method"],
                path=safe_path(scope["path"]),
                status=status,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
            clear_contextvars()

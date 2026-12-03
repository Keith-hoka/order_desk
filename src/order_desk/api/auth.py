"""JWT bearer authentication for the extraction API (Phase 4).

HS256 symmetric signing with a single secret from JWT_SECRET. When the
secret is unset, auth is disabled -- a dev/test convenience, never a
production default (Docker Compose ships a secret, and the deploy docs
require one). Only business endpoints are guarded; /health and /ready stay
open so infra probes can reach them.

Claims are minimal: sub (client id), exp (expiry), iat. Scopes/roles are
deferred to the multi-tenant Phase 11, where they are actually needed.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

ALGORITHM = "HS256"
DEFAULT_TTL_SECONDS = 3600
SERVICE_SCOPE = "auth:service"

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    sub: str
    org_id: str | None = None
    scopes: tuple[str, ...] = ()
    # "web": minted by the review UI for a signed-in person
    via: str | None = None

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes


def issue_token(
    secret: str,
    sub: str,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    org_id: str | None = None,
    scopes: list[str] | tuple[str, ...] = (),
) -> str:
    now = int(time.time())
    payload = {"sub": sub, "iat": now, "exp": now + ttl_seconds}
    if org_id is not None:
        payload["org_id"] = org_id
    if scopes:
        payload["scopes"] = list(scopes)
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def decode_token(secret: str, token: str, previous: str = "") -> Principal:
    """`previous` is the secret being retired: a token signed with it is
    still accepted, so the secret can be changed without signing everyone out."""
    try:
        payload = jwt.decode(token, secret, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=401, detail="token expired") from exc
    except jwt.InvalidSignatureError as exc:
        if not previous:
            raise HTTPException(status_code=401, detail="invalid token") from exc
        return decode_token(previous, token)
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=401, detail="invalid token") from exc
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub:
        raise HTTPException(status_code=401, detail="token missing subject")
    org_id = payload.get("org_id")
    scopes = payload.get("scopes", [])
    scopes_tuple = tuple(scopes) if isinstance(scopes, list) else ()
    return Principal(
        sub=sub,
        org_id=org_id if isinstance(org_id, str) else None,
        scopes=scopes_tuple,
        via=payload.get("via") if isinstance(payload.get("via"), str) else None,
    )


def require_auth(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Principal | None:
    """Guard dependency: enforce a valid bearer token when a secret is set."""
    secret = getattr(request.app.state, "jwt_secret", "")
    if not secret:
        return None  # auth disabled (no secret configured)
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    previous = getattr(request.app.state, "jwt_secret_previous", "")
    principal = decode_token(secret, credentials.credentials, previous)
    # the web server's sign-in token checks passwords and registers accounts;
    # it carries no org, which elsewhere would mean "every org"
    if principal.has_scope(SERVICE_SCOPE) and not request.url.path.startswith("/auth/"):
        raise HTTPException(status_code=403, detail="service token is for /auth only")
    if principal.via == "web":
        _check_membership(request, principal)
    return principal


def _check_membership(request: Request, principal: Principal) -> None:
    """A person's token is only as good as their account is today.

    The review UI mints a token on every request from a browser session that
    lasts for weeks, so the session alone would keep a removed member in. The
    account must still exist, in that org, and hold the role the scopes claim.
    """
    user = request.app.state.users.get(principal.sub)
    admin = principal.has_scope("org:admin")
    if user is None or user.org_id != principal.org_id or (admin and user.role != "admin"):
        raise HTTPException(status_code=401, detail="this account no longer has access")

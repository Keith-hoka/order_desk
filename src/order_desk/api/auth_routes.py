"""Sign-in, sign-up and membership endpoints (Phase 12).

/auth/* is called by the web server, never a browser: it requires the
auth:service scope, so only a holder of the service secret can ask the API to
check a password. /org/members is an org admin acting on their own org -- the
org always comes from the token, never the request.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from order_desk.api.auth import Principal
from order_desk.api.login_guard import MAX_ADDRESS_CHARS
from order_desk.api.scopes import require_scope
from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.api.users import (
    MAX_PASSWORD_BYTES,
    MIN_PASSWORD_CHARS,
    DuplicateUser,
    UserRecord,
    authenticate,
    new_org_id,
    normalize_email,
    register,
)

auth_router = APIRouter(prefix="/auth")
members_router = APIRouter(prefix="/org/members")

service_only = require_scope("auth:service")
admin_only = require_scope("org:admin")


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    # where the web server saw the attempt come from; empty when it cannot say
    client: str = ""
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    org_id: str
    role: str


def _out(user: UserRecord) -> UserOut:
    return UserOut(email=user.email, org_id=user.org_id, role=user.role)


def _checked(creds: Credentials) -> Credentials:
    """Reject a new account's email or password that cannot be valid."""
    email = normalize_email(creds.email)
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        raise HTTPException(status_code=422, detail="a valid email is required")
    too_short = len(creds.password) < MIN_PASSWORD_CHARS
    if too_short or len(creds.password.encode()) > MAX_PASSWORD_BYTES:
        raise HTTPException(
            status_code=422,
            detail=f"password must be {MIN_PASSWORD_CHARS} characters to "
            f"{MAX_PASSWORD_BYTES} bytes long",
        )
    return creds


def _org(principal: Principal | None) -> str:
    return principal.org_id if principal and principal.org_id else DEMO_ORG_ID


def _actor(principal: Principal | None) -> str:
    return principal.sub if principal is not None else "anonymous"


@auth_router.post("/login", response_model=UserOut)
def login(
    creds: Credentials, request: Request, _: Principal | None = Depends(service_only)
) -> UserOut:
    state, email = request.app.state, normalize_email(creds.email)
    if len(email) > MAX_ADDRESS_CHARS:  # no account has it: not worth remembering
        raise HTTPException(status_code=401, detail="invalid credentials")
    source = creds.client.strip()[:64]
    # both are counted before the password is looked at, whatever the other says
    waits = [state.login_guard.enter(email)]
    if source:
        waits.append(state.source_guard.enter(source))
    wait = max(waits)
    if wait:
        minutes = -(-wait // 60)
        raise HTTPException(
            status_code=429,
            detail=f"too many wrong passwords; try again in {minutes} minute(s)",
            headers={"Retry-After": str(wait)},
        )
    user = authenticate(state.users, creds.email, creds.password)
    if user is None:
        known = state.users.get(email)
        if known is not None and state.login_guard.closed(email):
            state.audit.record(known.org_id, email, "auth.locked")
        # one message for a wrong password and an unknown email
        raise HTTPException(status_code=401, detail="invalid credentials")
    state.login_guard.succeeded(email)
    if source:
        state.source_guard.forgive(source)
    request.app.state.audit.record(user.org_id, user.email, "auth.login")
    return _out(user)


@auth_router.post("/signup", response_model=UserOut, status_code=201)
def signup(
    creds: Credentials, request: Request, _: Principal | None = Depends(service_only)
) -> UserOut:
    """Register an account that founds its own org and is its admin."""
    if not request.app.state.settings.signup_open:
        raise HTTPException(status_code=403, detail="sign-up is closed on this server")
    _checked(creds)
    try:
        user = register(request.app.state.users, creds.email, creds.password, new_org_id(), "admin")
    except DuplicateUser as exc:
        raise HTTPException(status_code=409, detail="that email already has an account") from exc
    request.app.state.audit.record(user.org_id, user.email, "auth.signup")
    return _out(user)


class SsoIdentity(BaseModel):
    """What the web server learned from the identity provider's ID token."""

    model_config = ConfigDict(extra="forbid")

    issuer: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    email: str
    email_verified: StrictBool


def _refuse(reason: str) -> HTTPException:
    return HTTPException(status_code=403, detail=reason)


@auth_router.post("/sso", response_model=UserOut)
def sso(identity: SsoIdentity, request: Request, _: Principal | None = Depends(service_only)):
    """Who an SSO identity is here; a first sign-in creates the account.

    A known (issuer, subject) is that account, whatever its email says now.
    Otherwise the provider must vouch for the email, and the email's domain
    must be one an org has claimed: the newcomer joins that org as a reviewer.
    An account that already has that email is linked if it is in the same org
    and not yet signed in by another identity, and never moved if it is in
    another org.
    """
    state = request.app.state
    user = state.users.find_sso(identity.issuer, identity.subject)
    if user is None:
        if not identity.email_verified:
            raise _refuse("the identity provider has not verified this email address")
        email = normalize_email(identity.email)
        domain = email.rpartition("@")[2]
        org_id = state.org_settings.org_for_sso_domain(domain)
        if org_id is None:
            raise _refuse(f"no organisation has claimed {domain} for single sign-on")
        user = state.users.get(email)
        if user is None:
            user = UserRecord(email, org_id, "reviewer")
            state.users.add(user, None, sso=(identity.issuer, identity.subject))
            state.audit.record(org_id, email, "auth.sso.provisioned")
        elif user.org_id != org_id:
            raise _refuse("this email already has an account in another organisation")
        elif state.users.sso_identity(email) is not None:
            # a recycled address: the newcomer does not inherit the account
            raise _refuse("this account is signed in by a different identity; ask an admin")
        else:
            state.users.link_sso(email, identity.issuer, identity.subject)
    state.audit.record(user.org_id, user.email, "auth.sso.login")
    return _out(user)


@members_router.get("", response_model=list[UserOut])
def list_members(
    request: Request, principal: Principal | None = Depends(admin_only)
) -> list[UserOut]:
    return [_out(u) for u in request.app.state.users.list_org(_org(principal))]


@members_router.post("", response_model=UserOut, status_code=201)
def add_member(
    creds: Credentials, request: Request, principal: Principal | None = Depends(admin_only)
) -> UserOut:
    """Add a reviewer to the caller's org. Granting admin is a privilege
    escalation that deserves its own flow, so the role is not a parameter."""
    _checked(creds)
    try:
        user = register(
            request.app.state.users, creds.email, creds.password, _org(principal), "reviewer"
        )
    except DuplicateUser as exc:
        raise HTTPException(status_code=409, detail="that email already has an account") from exc
    request.app.state.audit.record(user.org_id, _actor(principal), "member.added", user.email)
    return _out(user)


@members_router.delete("/{email}")
def remove_member(
    email: str, request: Request, principal: Principal | None = Depends(admin_only)
) -> dict:
    """Remove a reviewer from the caller's org.

    A user in another org is reported exactly like a missing one. Admins are
    not removable here: an org must keep an admin, and only ever removing
    reviewers is the simplest way to guarantee it.
    """
    users = request.app.state.users
    target = users.get(email)
    if target is None or target.org_id != _org(principal):
        raise HTTPException(status_code=404, detail="no such member")
    if target.email == normalize_email(_actor(principal)):
        raise HTTPException(status_code=400, detail="you cannot remove yourself")
    if target.role == "admin":
        raise HTTPException(status_code=400, detail="admins cannot be removed here")
    users.remove(target.email, target.org_id)
    request.app.state.audit.record(target.org_id, _actor(principal), "member.removed", target.email)
    return {"removed": target.email}

"""Review API endpoints (Phase 7). Guarded by the same JWT auth as /extract."""

from __future__ import annotations

import hashlib
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request

from order_desk.api.auth import Principal, require_auth
from order_desk.api.job_routes import job_out
from order_desk.api.org_settings import DomainTaken
from order_desk.api.review_models import (
    AuditEventOut,
    ExtractRequest,
    FieldFlagOut,
    FulfillmentOut,
    InboundTokenCreated,
    InboundTokenStatus,
    InboxExtractRequest,
    JobOut,
    MailboxSettingIn,
    MailboxSettingOut,
    ReviewAction,
    ReviewItemOut,
    SsoDomain,
    SsoDomainStatus,
    WebhookSettingIn,
    WebhookSettingOut,
)
from order_desk.api.scopes import require_scope
from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.flywheel.corrections import apply_edits
from order_desk.ingest.source import ImapSource
from order_desk.ingest.standardize import message_key
from order_desk.jobs.handlers import INBOX_PULL_LIMIT
from order_desk.review.priority import ReviewItem, ReviewStatus

REQUIRED_FIELDS = (
    "customer_po_text",
    "delivery_address_text",
    "buyer_name_text",
    "requested_date_text",
)


def _missing_required_fields(extraction: dict) -> list[str]:
    """Field paths still empty after the reviewer's corrections.

    An approve is a claim that the order is complete; every header field and
    every remaining line's product and quantity must be filled to make it, and
    an order with no lines at all is not an order.
    """
    missing = [f for f in REQUIRED_FIELDS if not extraction.get(f)]
    if not extraction.get("line_items"):
        missing.append("line_items")
    for i, li in enumerate(extraction.get("line_items", [])):
        if not li.get("product_text"):
            missing.append(f"line_items.{i}.product_text")
        if li.get("quantity") in (None, ""):
            missing.append(f"line_items.{i}.quantity")
    return missing


review_router = APIRouter(prefix="/exceptions")
org_router = APIRouter(prefix="/org")


def _masked(url: str) -> str:
    return url[:34] + "…" if len(url) > 38 else url


def _actor(principal: Principal | None) -> str:
    return principal.sub if principal is not None else "anonymous"


def _audit(
    request: Request,
    principal: Principal | None,
    action: str,
    target: str | None = None,
    detail: dict | None = None,
    org_id: str | None = None,
) -> None:
    """Record one event in the acting org's trail (the item's org when given)."""
    request.app.state.audit.record(
        org_id or _org_of(principal) or DEMO_ORG_ID, _actor(principal), action, target, detail
    )


@org_router.get("/audit", response_model=list[AuditEventOut])
def list_audit(
    request: Request,
    limit: int = 100,
    principal: Principal | None = Depends(require_scope("org:admin")),
) -> list[AuditEventOut]:
    """The caller's org's most recent audit events, newest first."""
    events = request.app.state.audit.list(_org_of(principal) or DEMO_ORG_ID, min(limit, 500))
    return [
        AuditEventOut(at=e.at, actor=e.actor, action=e.action, target=e.target, detail=e.detail)
        for e in events
    ]


@org_router.get("/slack-webhook", response_model=WebhookSettingOut)
def get_slack_webhook(
    request: Request, principal: Principal | None = Depends(require_auth)
) -> WebhookSettingOut:
    settings = request.app.state.org_settings
    url = settings.get_webhook(_org_of(principal) or DEMO_ORG_ID)
    return WebhookSettingOut(configured=bool(url), masked=_masked(url) if url else None)


@org_router.put("/slack-webhook", response_model=WebhookSettingOut)
def set_slack_webhook(
    req: WebhookSettingIn,
    request: Request,
    principal: Principal | None = Depends(require_scope("org:admin")),
) -> WebhookSettingOut:
    """Store the org's Slack webhook; fulfilment notifies it on this org's orders."""
    url = req.url.strip()
    if url and not url.startswith("https://"):
        raise HTTPException(status_code=400, detail="webhook URL must start with https://")
    settings = request.app.state.org_settings
    settings.set_webhook(_org_of(principal) or DEMO_ORG_ID, url)
    _audit(request, principal, "settings.webhook.set" if url else "settings.webhook.cleared")
    return WebhookSettingOut(configured=bool(url), masked=_masked(url) if url else None)


@org_router.get("/mailbox", response_model=MailboxSettingOut)
def get_mailbox(
    request: Request, principal: Principal | None = Depends(require_auth)
) -> MailboxSettingOut:
    mb = request.app.state.org_settings.get_mailbox(_org_of(principal) or DEMO_ORG_ID)
    if mb["host"] and mb["address"] and mb["password"]:
        return MailboxSettingOut(
            configured=True, host=mb["host"], address=mb["address"], source="org"
        )
    # reflect the server-wide fallback the Extract endpoint would actually use
    env = request.app.state.settings
    if env.imap_host and env.imap_username and env.imap_password:
        return MailboxSettingOut(
            configured=True, host=env.imap_host, address=env.imap_username, source="server"
        )
    return MailboxSettingOut(configured=False, host=None, address=None)


@org_router.put("/mailbox", response_model=MailboxSettingOut)
def set_mailbox(
    req: MailboxSettingIn,
    request: Request,
    principal: Principal | None = Depends(require_scope("org:admin")),
) -> MailboxSettingOut:
    """Store the org's mailbox; the queue's Extract button pulls from it."""
    if (req.host or req.address or req.password) and not (
        req.host and req.address and req.password
    ):
        raise HTTPException(
            status_code=400, detail="host, address and password are all required (or all empty)"
        )
    settings = request.app.state.org_settings
    settings.set_mailbox(_org_of(principal) or DEMO_ORG_ID, req.host, req.address, req.password)
    configured = bool(req.host)
    if configured:
        detail = {"host": req.host, "address": req.address}  # never the password
        _audit(request, principal, "settings.mailbox.set", detail=detail)
    else:
        _audit(request, principal, "settings.mailbox.cleared")
    return MailboxSettingOut(
        configured=configured,
        host=req.host or None,
        address=req.address or None,
        source="org" if configured else None,
    )


_DOMAIN = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")
# anyone can hold an address at these, so a claim would let strangers in
PUBLIC_MAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "yahoo.com",
        "icloud.com",
        "qq.com",
        "foxmail.com",
        "163.com",
        "126.com",
    }
)
TXT_PREFIX = "_order-desk-verify"


def dns_txt_lookup(name: str) -> list[str]:
    """The TXT records published at `name`; empty when there are none."""
    import dns.exception
    import dns.resolver

    try:
        answer = dns.resolver.resolve(name, "TXT", lifetime=5)
    except dns.exception.DNSException:
        return []
    return [b"".join(record.strings).decode(errors="replace") for record in answer]


def _claim_out(claim, is_admin: bool) -> SsoDomainStatus:
    pending = bool(claim.domain) and not claim.verified
    return SsoDomainStatus(
        domain=claim.domain,
        verified=claim.verified,
        txt_name=f"{TXT_PREFIX}.{claim.domain}" if pending else None,
        txt_value=claim.token if pending and is_admin else None,
    )


def _is_admin(principal: Principal | None) -> bool:
    return principal is None or principal.has_scope("org:admin")


@org_router.get("/sso-domain", response_model=SsoDomainStatus)
def get_sso_domain(
    request: Request, principal: Principal | None = Depends(require_auth)
) -> SsoDomainStatus:
    claim = request.app.state.org_settings.get_sso_claim(_org_of(principal) or DEMO_ORG_ID)
    return _claim_out(claim, _is_admin(principal))


@org_router.put("/sso-domain", response_model=SsoDomainStatus)
def set_sso_domain(
    req: SsoDomain,
    request: Request,
    principal: Principal | None = Depends(require_scope("org:admin")),
) -> SsoDomainStatus:
    """Claim the email domain whose single-sign-on users join this org as
    reviewers on their first sign-in.

    Typing a domain proves nothing, so the claim starts unverified and routes
    nobody: the response names a DNS TXT record to publish, and
    POST /org/sso-domain/verify turns the claim on once it is found there.
    """
    domain = req.domain.strip().lower().removeprefix("@")
    if domain and not _DOMAIN.fullmatch(domain):
        raise HTTPException(status_code=400, detail="enter a domain like example.com")
    if domain in PUBLIC_MAIL_DOMAINS:
        raise HTTPException(status_code=400, detail=f"{domain} is a public mailbox domain")
    settings = request.app.state.org_settings
    org_id = _org_of(principal) or DEMO_ORG_ID
    settings.set_sso_claim(org_id, domain, secrets.token_urlsafe(24) if domain else "")
    if domain:
        _audit(request, principal, "settings.sso_domain.set", detail={"domain": domain})
    else:
        _audit(request, principal, "settings.sso_domain.cleared")
    return _claim_out(settings.get_sso_claim(org_id), is_admin=True)


@org_router.post("/sso-domain/verify", response_model=SsoDomainStatus)
def verify_sso_domain(
    request: Request, principal: Principal | None = Depends(require_scope("org:admin"))
) -> SsoDomainStatus:
    """Look for the claim's token in the domain's DNS and, if it is there,
    turn the claim on."""
    settings = request.app.state.org_settings
    org_id = _org_of(principal) or DEMO_ORG_ID
    claim = settings.get_sso_claim(org_id)
    if not claim.domain:
        raise HTTPException(status_code=400, detail="claim a domain first")
    if not claim.verified:
        name = f"{TXT_PREFIX}.{claim.domain}"
        if claim.token not in request.app.state.txt_lookup(name):
            raise HTTPException(
                status_code=409, detail=f"the TXT record at {name} does not hold the value yet"
            )
        try:
            settings.verify_sso_claim(org_id)
        except DomainTaken as exc:
            raise HTTPException(
                status_code=409, detail=f"{claim.domain} is held by another organisation"
            ) from exc
        _audit(request, principal, "settings.sso_domain.verified", detail={"domain": claim.domain})
    return _claim_out(settings.get_sso_claim(org_id), is_admin=True)


def hash_inbound_token(token: str) -> str:
    """What is stored and looked up. A fast hash is right for a 256-bit random
    token: there is nothing to brute-force, and the lookup can use an index."""
    return hashlib.sha256(token.encode()).hexdigest()


@org_router.get("/inbound-token", response_model=InboundTokenStatus)
def get_inbound_token(
    request: Request, principal: Principal | None = Depends(require_auth)
) -> InboundTokenStatus:
    settings = request.app.state.org_settings
    token_hash = settings.get_inbound_token_hash(_org_of(principal) or DEMO_ORG_ID)
    return InboundTokenStatus(configured=bool(token_hash))


@org_router.post("/inbound-token", response_model=InboundTokenCreated)
def rotate_inbound_token(
    request: Request, principal: Principal | None = Depends(require_scope("org:admin"))
) -> InboundTokenCreated:
    """Issue the org's inbound webhook token, replacing any earlier one.

    This response is the only time the token exists outside the caller's
    hands: only its hash is kept.
    """
    token = secrets.token_urlsafe(32)
    request.app.state.org_settings.set_inbound_token_hash(
        _org_of(principal) or DEMO_ORG_ID, hash_inbound_token(token)
    )
    _audit(request, principal, "settings.inbound_token.rotated")
    base = request.app.state.settings.public_api_url or str(request.base_url)
    return InboundTokenCreated(token=token, url=f"{base.rstrip('/')}/inbound/{token}")


@org_router.delete("/inbound-token", response_model=InboundTokenStatus)
def clear_inbound_token(
    request: Request, principal: Principal | None = Depends(require_scope("org:admin"))
) -> InboundTokenStatus:
    """Turn the org's inbound webhook off; the old URL stops working at once."""
    request.app.state.org_settings.set_inbound_token_hash(_org_of(principal) or DEMO_ORG_ID, "")
    _audit(request, principal, "settings.inbound_token.cleared")
    return InboundTokenStatus(configured=False)


def _get_store(request: Request):
    store = getattr(request.app.state, "review_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="review store not configured")
    return store


def _to_out(item: ReviewItem) -> ReviewItemOut:
    return ReviewItemOut(
        id=item.id,
        subject=item.subject,
        body=item.body,
        extraction=item.extraction,
        field_flags=[FieldFlagOut(**vars(f)) for f in item.field_flags],
        asks=item.asks,
        violations=item.violations,
        priority=item.priority,
        status=item.status,
        edits=item.edits,
        fulfillment=FulfillmentOut(**item.fulfillment) if item.fulfillment else None,
    )


def _org_of(principal: Principal | None) -> str | None:
    """Scope requests to the caller's org; None means no tenant filtering."""
    return principal.org_id if principal is not None else None


@review_router.get("", response_model=list[ReviewItemOut])
def list_exceptions(
    request: Request, principal: Principal | None = Depends(require_auth)
) -> list[ReviewItemOut]:
    store = _get_store(request)
    return [_to_out(it) for it in store.list_items(org_id=_org_of(principal))]


def _require_extractor(request: Request) -> None:
    if getattr(request.app.state, "live_extractor", None) is None:
        raise HTTPException(
            status_code=503,
            detail="live extraction not configured (needs VLLM_BASE_URL and OPENAI_API_KEY)",
        )


@review_router.post("/extract", response_model=JobOut, status_code=202)
def live_extract(
    req: ExtractRequest, request: Request, principal: Principal | None = Depends(require_auth)
) -> JobOut:
    """Queue one pasted email for the live pipeline; the item lands in the
    caller's queue when a worker has run it."""
    _require_extractor(request)
    payload = {"subject": req.subject, "body": req.body, "actor": _actor(principal)}
    job = request.app.state.jobs.enqueue(
        _org_of(principal) or DEMO_ORG_ID, "extract_email", payload
    )
    return job_out(job)


# recorded in notify_error when fulfilment had nowhere to send a notification;
# the UI shows it verbatim so a "Sent to ERP" never implies anyone was told
NO_NOTIFY_CHANNEL = "no notification channel configured"


@review_router.post("/extract-inbox", response_model=list[JobOut], status_code=202)
def extract_inbox(
    req: InboxExtractRequest,
    request: Request,
    principal: Principal | None = Depends(require_auth),
) -> list[JobOut]:
    """Queue a pull of a mailbox's recent unseen emails; returns the jobs.

    A stored mailbox -- the org's from /settings, else the server's IMAP_*
    environment -- is pulled by a job, which reads the credentials when it
    runs. A reviewer may instead supply their own mailbox (host + address +
    app password): those credentials are used for one connection inside this
    request and never stored, so they never reach the queue; each fetched
    message is queued for extraction. An address alone is never enough to
    reach an arbitrary inbox.
    """
    _require_extractor(request)
    settings = request.app.state.settings
    queue = request.app.state.jobs
    org_id = _org_of(principal) or DEMO_ORG_ID
    actor = _actor(principal)
    org_mb = request.app.state.org_settings.get_mailbox(org_id)
    org_mb_ok = bool(org_mb["host"] and org_mb["address"] and org_mb["password"])
    address = req.address.strip().lower()
    if req.password:
        if not req.host:
            raise HTTPException(status_code=400, detail="host is required with a password")
        source = ImapSource(req.host, req.address, req.password, mailbox=req.mailbox)
        try:
            raws = list(source.fetch_raw(limit=INBOX_PULL_LIMIT))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"mailbox fetch failed: {exc}") from exc
        jobs = [queue.enqueue_email(org_id, message_key(raw), "imap", raw, actor) for raw in raws]
        queued = [job_out(job) for job in jobs if job is not None]
        detail = {
            "address": req.address,
            "fetched": len(raws),
            "queued": len(queued),
            "duplicates": len(raws) - len(queued),
        }
        _audit(request, principal, "mailbox.pulled", detail=detail)
        return queued
    if org_mb_ok and (not address or address == org_mb["address"].lower()):
        which = "org"  # the org's mailbox, configured in /settings
    elif settings.imap_host and settings.imap_username and settings.imap_password:
        # server-wide fallback (IMAP_* environment)
        if address and address != settings.imap_username.lower():
            raise HTTPException(
                status_code=400,
                detail=f"'{req.address}' is not a configured mailbox; "
                "set it in Settings or enter its host and app password",
            )
        which = "server"
    else:
        raise HTTPException(status_code=503, detail="no mailbox configured — set one in Settings")
    return [job_out(queue.enqueue(org_id, "pull_mailbox", {"mailbox": which, "actor": actor}))]


# the 66 committed human-test emails carry 4-digit ids (EXC-0000..EXC-0065);
# live-extracted items carry hex ids and are the deletable ones
SEED_ID = re.compile(r"^EXC-\d{4}$")


@review_router.delete("/{item_id}")
def delete_exception(
    item_id: str, request: Request, principal: Principal | None = Depends(require_auth)
) -> dict:
    """Remove a live-extracted item; the committed seed queue is off limits."""
    store = _get_store(request)
    item = store.get_item(item_id, org_id=_org_of(principal))
    if item is None:
        raise HTTPException(status_code=404, detail="exception not found")
    if SEED_ID.fullmatch(item.id):
        raise HTTPException(status_code=403, detail="seed items cannot be deleted")
    store.delete_item(item_id)
    _audit(request, principal, "item.deleted", item_id, {"subject": item.subject}, item.org_id)
    return {"deleted": item_id}


@review_router.get("/{item_id}", response_model=ReviewItemOut)
def get_exception(
    item_id: str, request: Request, principal: Principal | None = Depends(require_auth)
) -> ReviewItemOut:
    store = _get_store(request)
    item = store.get_item(item_id, org_id=_org_of(principal))
    if item is None:
        raise HTTPException(status_code=404, detail="exception not found")
    return _to_out(item)


@review_router.post("/{item_id}/review", response_model=ReviewItemOut)
def submit_review(
    item_id: str,
    action: ReviewAction,
    request: Request,
    principal: Principal | None = Depends(require_auth),
) -> ReviewItemOut:
    store = _get_store(request)

    # approving claims the order is complete -- validate BEFORE recording the
    # decision, so a blocked approve leaves the item untouched
    if action.action == ReviewStatus.APPROVED:
        current = store.get_item(item_id, org_id=_org_of(principal))
        if current is None:
            raise HTTPException(status_code=404, detail="exception not found")
        # a routed-away item (no extraction) validates against the empty
        # skeleton -- approvable only once the reviewer has built the order
        missing = _missing_required_fields(apply_edits(current.extraction, current.edits))
        if missing:
            raise HTTPException(
                status_code=422,
                detail={"error": "required fields missing", "missing": missing},
            )

    item = store.submit_review(item_id, action.action, action.edits, org_id=_org_of(principal))
    if item is None:
        raise HTTPException(status_code=404, detail="exception not found")

    out = _to_out(item)
    if action.action == ReviewStatus.EDITED:
        outcome: dict = {"fields": sorted(action.edits)}
    else:
        outcome = {}
    sink = getattr(request.app.state, "order_sink", None)
    notifier = getattr(request.app.state, "notifier", None)
    # two-step flow: saving corrections (EDITED) only records them; APPROVED is
    # the send. Idempotent per version -- the same corrections never go out
    # twice; new corrections on an already-sent order go out as an amendment.
    prior = item.fulfillment
    prior_submitted = bool(prior and prior.get("submitted"))
    # legacy records are stamped with for_edits at store load, so this compares
    # what was sent against what the reviewer has corrected since
    already_sent = prior_submitted and prior.get("for_edits") == item.edits
    if (
        action.action == ReviewStatus.APPROVED
        and sink is not None
        and notifier is not None
        and not already_sent
    ):
        from order_desk.fulfillment.fulfill import fulfill_order

        # a customer org that configured its own Slack webhook gets notified
        # there; otherwise the globally configured notifier applies
        from order_desk.fulfillment.notify import SlackWebhookNotifier

        org_webhook = request.app.state.org_settings.get_webhook(item.org_id)
        if org_webhook:
            notifier = SlackWebhookNotifier(org_webhook)
        has_channel = isinstance(notifier, SlackWebhookNotifier)

        # an edited item goes downstream as the reviewer corrected it, not as
        # the model first extracted it; a routed-away item goes downstream as
        # the order the reviewer built from scratch
        extraction = apply_edits(item.extraction, item.edits)
        amends = prior.get("order_id") if prior_submitted else None

        try:
            fr = fulfill_order(extraction, sink, notifier, amends=amends)
            recorded = {
                "submitted": fr.submitted,
                "order_id": fr.order_id,
                "reason": fr.reason,
                "unresolved": fr.unresolved,
                "issues": fr.issues,
                "amends": amends,
                "for_edits": dict(item.edits),
                "notify_error": fr.notify_error or (None if has_channel else NO_NOTIFY_CHANNEL),
                "by": _actor(principal),
            }
            outcome = {k: recorded[k] for k in ("submitted", "order_id", "reason", "amends")}
            # a failed amendment must not erase the receipt of the order that
            # IS in the ERP; report it live but keep the original on record
            if fr.submitted or not prior_submitted:
                store.record_fulfillment(item.id, recorded)
            out.fulfillment = FulfillmentOut(**recorded)
        except Exception as exc:  # fulfillment failure must not fail the approval
            out.fulfillment = FulfillmentOut(
                submitted=False,
                order_id=None,
                reason=f"error: {exc}",
                unresolved=[],
            )
            outcome = {"submitted": False, "reason": f"error: {exc}"}
    _audit(request, principal, f"review.{action.action.value}", item.id, outcome, item.org_id)
    return out

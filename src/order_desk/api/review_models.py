"""Response/request schemas for the review API (Phase 7)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from order_desk.review.priority import ReviewStatus


class FieldFlagOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    raw_confidence: float
    calibrated_confidence: float
    in_band: bool


class FulfillmentOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submitted: bool
    order_id: str | None
    reason: str
    unresolved: list[str]
    # quantity-rule violations (below_moq / above_max / missing) behind a hold
    issues: list[str] = []
    # original order id when this submission amended an already-sent order
    amends: str | None = None
    # notification is best-effort; a failed webhook is reported, not fatal
    notify_error: str | None = None
    # the edits snapshot this outcome fulfilled; lets a client tell whether the
    # current corrections have been sent or still await an approve
    for_edits: dict[str, str] | None = None
    # and the picks it was sent with
    for_picks: dict | None = None
    # who approved it: the receipt itself says who sent the order
    by: str | None = None


class AuditEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: datetime
    actor: str
    action: str
    target: str | None
    detail: dict


class JobOut(BaseModel):
    """A queued piece of work as its org sees it; the payload stays private."""

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: str
    status: str  # queued | running | succeeded | failed
    attempts: int
    max_attempts: int
    error: str | None
    result: dict | None
    created_at: datetime
    finished_at: datetime | None


class ReviewItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    subject: str
    body: str
    extraction: dict | None
    field_flags: list[FieldFlagOut]
    asks: list[str]
    violations: list[str]
    priority: float
    status: ReviewStatus
    edits: dict[str, str]
    fulfillment: FulfillmentOut | None = None
    # API-path flags as code + field path + parameters, for the UI to phrase
    checks: list[dict] = []
    # the message's attachments (metadata; bytes come from .../attachments/N)
    documents: list[dict] = []
    sender: str | None = None
    # the reviewer's choices, and the customer and per-line SKU they give
    picks: dict = {}
    resolution: dict | None = None
    # what stops an approve right now, as field paths; empty when it can go
    blockers: list[str] = []


class MasterImport(BaseModel):
    """A product or customer list as a .xlsx or .csv file."""

    model_config = ConfigDict(extra="forbid")

    name: str
    content_base64: str
    # field -> the file's header for it, where the automatic match is wrong
    mapping: dict[str, str] = {}
    deactivate_missing: bool = False


class AliasRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mention: str
    customer_code: str | None = None


class PicksIn(BaseModel):
    """A reviewer's choices: the customer's code, and a SKU for a line index."""

    model_config = ConfigDict(extra="forbid")

    customer: str | None = None
    lines: dict[str, str] = {}  # line index (digits) -> SKU


class UploadedFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    content_base64: str


class UploadRequest(BaseModel):
    """Documents dropped on the review screen: a PDF, a photo, a screenshot
    of a chat, a spreadsheet. Together they are one message."""

    model_config = ConfigDict(extra="forbid")

    files: list[UploadedFile]
    note: str = ""


class ReviewAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ReviewStatus  # approved | edited | rejected
    edits: dict[str, str] = {}


class ExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str
    body: str


class WebhookSettingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str  # empty string clears the webhook


class WebhookSettingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configured: bool
    masked: str | None  # enough to recognise, never the full secret


class SsoDomain(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain: str  # empty releases the claim


class SsoDomainStatus(BaseModel):
    """An org's claim to an email domain, and how to prove it."""

    model_config = ConfigDict(extra="forbid")

    domain: str
    verified: bool
    # the DNS TXT record that proves the domain is the org's; shown to admins
    # while the claim is unverified
    txt_name: str | None = None
    txt_value: str | None = None


class InboundTokenStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configured: bool  # the token itself is never shown again


class InboundTokenCreated(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str
    url: str  # what goes into the mail provider's inbound webhook setting


class MailboxSettingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str
    address: str
    password: str  # all-empty clears the mailbox


class MailboxSettingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configured: bool
    host: str | None
    address: str | None  # the password is never echoed back
    # "org": set in /settings; "server": the IMAP_* environment fallback.
    # the UI hides the credential form only for an org-level setting -- hiding
    # it over the server fallback would leave no way to configure the org's own
    source: str | None = None


class InboxExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str = ""  # empty: pull the org's configured mailbox
    # reviewer-supplied mailbox credentials: request-scoped, used for the one
    # connection and never stored. Empty password falls back to the mailbox
    # configured server-side (IMAP_* environment).
    host: str = ""
    password: str = ""
    mailbox: str = "INBOX"

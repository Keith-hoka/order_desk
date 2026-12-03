"""ORM tables: every piece of application state in one schema.

JSON columns are JSONB on Postgres. Row classes are persistence shapes only;
the stores translate them to and from the domain dataclasses, so nothing
outside this package imports a Row.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JSONType = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
# SQLite only autoincrements a plain INTEGER primary key
AutoId = BigInteger().with_variant(Integer, "sqlite")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class OrgRow(Base):
    __tablename__ = "orgs"

    org_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    plan: Mapped[str] = mapped_column(String(32))


class UserRow(Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), primary_key=True)
    # null for an account that only ever signs in through SSO
    password_hash: Mapped[str | None] = mapped_column(String(255))
    org_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(32))
    sso_issuer: Mapped[str | None] = mapped_column(String(512))
    sso_subject: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReviewItemRow(Base):
    __tablename__ = "review_items"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(64), index=True)
    subject: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    extraction: Mapped[dict | None] = mapped_column(JSONType)
    field_flags: Mapped[list] = mapped_column(JSONType)
    asks: Mapped[list] = mapped_column(JSONType)
    violations: Mapped[list] = mapped_column(JSONType)
    priority: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16))
    edits: Mapped[dict] = mapped_column(JSONType)
    fulfillment: Mapped[dict | None] = mapped_column(JSONType)
    # Phase 13.1; null on rows written before it
    checks: Mapped[list | None] = mapped_column(JSONType)
    documents: Mapped[list | None] = mapped_column(JSONType)
    inbound_id: Mapped[str | None] = mapped_column(String(32))
    # Phase 13.2
    sender: Mapped[str | None] = mapped_column(String(320))
    customer_name_text: Mapped[str | None] = mapped_column(String(255))
    picks: Mapped[dict | None] = mapped_column(JSONType)
    resolution: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class OrgSettingsRow(Base):
    __tablename__ = "org_settings"

    org_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # *_enc columns hold Fernet tokens, never the secret itself
    slack_webhook_url_enc: Mapped[str] = mapped_column(Text, default="")
    mailbox_host: Mapped[str] = mapped_column(String(255), default="")
    mailbox_address: Mapped[str] = mapped_column(String(320), default="")
    mailbox_password_enc: Mapped[str] = mapped_column(Text, default="")
    # the system approved orders are written into: its kind, the account id, the key
    erp_kind: Mapped[str] = mapped_column(String(32), default="")
    erp_account: Mapped[str] = mapped_column(String(255), default="")
    erp_key_enc: Mapped[str] = mapped_column(Text, default="")
    # SHA-256 of the inbound webhook token; null while the webhook is off
    inbound_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    # the email domain this org claims for single sign-on; it routes users
    # here only once verified (the token was found in the domain's DNS)
    sso_domain: Mapped[str | None] = mapped_column(String(255), index=True)
    sso_domain_token: Mapped[str | None] = mapped_column(String(64))
    sso_domain_verified: Mapped[bool] = mapped_column(Boolean, default=False)


class UsageRow(Base):
    __tablename__ = "usage"

    org_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    period: Mapped[str] = mapped_column(String(7), primary_key=True)
    extractions: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0)


class AuditRow(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    org_id: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(320))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(128))
    detail: Mapped[dict] = mapped_column(JSONType)


class JobRow(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_status_run_after", "status", "run_after"),
        Index("ix_jobs_org_id_created_at", "org_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    # what the handler needs to do the work; never a secret
    payload: Mapped[dict] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer)
    max_attempts: Mapped[int] = mapped_column(Integer)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InboundEmailRow(Base):
    """The durable inbox: every raw message received, once per org."""

    __tablename__ = "inbound_emails"
    __table_args__ = (UniqueConstraint("org_id", "message_id", name="uq_inbound_org_message"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(64))
    message_id: Mapped[str] = mapped_column(String(255))
    source: Mapped[str] = mapped_column(String(16))
    # the original bytes: a text column would force a lossy decode
    raw: Mapped[bytes] = mapped_column(LargeBinary)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProductRow(Base):
    """An org's product master: what a mention is resolved against."""

    __tablename__ = "products"

    org_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    unit: Mapped[str] = mapped_column(String(32))
    moq: Mapped[int | None] = mapped_column(Integer)
    max_qty: Mapped[int | None] = mapped_column(Integer)
    price_cents: Mapped[int | None] = mapped_column(BigInteger)
    active: Mapped[bool] = mapped_column(Boolean)


class CustomerRow(Base):
    """An org's customers, and the addresses and domains each orders from."""

    __tablename__ = "customers"

    org_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    senders: Mapped[list] = mapped_column(JSONType)


class AliasRow(Base):
    """What a mention turned out to mean, learned from the review screen.
    customer_code is "" for an alias that holds for the whole org."""

    __tablename__ = "aliases"

    org_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    mention: Mapped[str] = mapped_column(String(255), primary_key=True)
    sku: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))
    uses: Mapped[int] = mapped_column(Integer)


class PurchaseRow(Base):
    """A product a customer has been keyed in for: what decides between
    variants the customer did not tell apart."""

    __tablename__ = "purchases"

    org_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), primary_key=True)


class OrderRow(Base):
    """An approved order, as sent: what an export writes out."""

    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(64), index=True)
    item_id: Mapped[str | None] = mapped_column(String(64))
    order_date: Mapped[str] = mapped_column(String(10))
    customer_code: Mapped[str | None] = mapped_column(String(64))
    customer_name: Mapped[str | None] = mapped_column(String(255))
    customer_po: Mapped[str | None] = mapped_column(Text)
    delivery_address: Mapped[str | None] = mapped_column(Text)
    buyer_name: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    amends: Mapped[str | None] = mapped_column(String(32))
    lines: Mapped[list] = mapped_column(JSONType)
    total_cents: Mapped[int] = mapped_column(BigInteger)
    created_by: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # the export batch it went out in; null while it waits
    batch_id: Mapped[str | None] = mapped_column(String(32), index=True)
    # it amends an order that was already exported: handled by a person
    changed_after_export: Mapped[bool] = mapped_column(Boolean)
    # a later order amended it before it was ever exported
    superseded: Mapped[bool] = mapped_column(Boolean)
    # the reference the org's own system gave it once it was written there,
    # and why the last attempt to write it failed, if it did
    erp_ref: Mapped[str | None] = mapped_column(String(64))
    erp_error: Mapped[str | None] = mapped_column(Text)
    # a send was started and neither confirmed nor refused: the order may be
    # there, so it must not go out again by another road
    erp_in_doubt: Mapped[bool] = mapped_column(Boolean, default=False)


class ExportBatchRow(Base):
    __tablename__ = "export_batches"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(64), index=True)
    profile: Mapped[str] = mapped_column(String(32))
    created_by: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    order_count: Mapped[int] = mapped_column(Integer)

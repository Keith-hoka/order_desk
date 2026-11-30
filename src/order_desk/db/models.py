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

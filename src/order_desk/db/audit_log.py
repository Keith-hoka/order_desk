"""The audit trail in the database."""

from __future__ import annotations

from datetime import UTC

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from order_desk.api.audit_log import AuditEvent
from order_desk.db.models import AuditRow


class SqlAuditLog:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(
        self,
        org_id: str,
        actor: str,
        action: str,
        target: str | None = None,
        detail: dict | None = None,
    ) -> None:
        with Session(self._engine) as session, session.begin():
            session.add(
                AuditRow(
                    org_id=org_id,
                    actor=actor,
                    action=action,
                    target=target,
                    detail=dict(detail or {}),
                )
            )

    def list(self, org_id: str, limit: int = 100) -> list[AuditEvent]:
        stmt = (
            select(AuditRow)
            .where(AuditRow.org_id == org_id)
            .order_by(AuditRow.id.desc())
            .limit(limit)
        )
        with Session(self._engine) as session:
            return [
                AuditEvent(
                    # SQLite hands timestamps back naive; they were stored in UTC
                    at=row.at if row.at.tzinfo else row.at.replace(tzinfo=UTC),
                    org_id=row.org_id,
                    actor=row.actor,
                    action=row.action,
                    target=row.target,
                    detail=row.detail,
                )
                for row in session.scalars(stmt)
            ]

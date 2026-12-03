"""Audit trail: who did what, to which item, when (Phase 12).

Append-only. Every state-changing action a person takes through the API
records one event, scoped to the org it happened in, so a reviewer's decision
is attributable after the fact -- a receipt says an order was sent; this says
who sent it. Detail is a small JSON object and never carries a secret.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol


@dataclass(frozen=True)
class AuditEvent:
    at: datetime
    org_id: str
    actor: str
    action: str
    target: str | None = None
    detail: dict = field(default_factory=dict)


class AuditLog(Protocol):
    def record(
        self,
        org_id: str,
        actor: str,
        action: str,
        target: str | None = None,
        detail: dict | None = None,
    ) -> None: ...

    def list(self, org_id: str, limit: int = 100) -> list[AuditEvent]:
        """The org's most recent events, newest first."""
        ...


class InMemoryAuditLog:
    """Dev/test trail: events live in a list and vanish on restart."""

    def __init__(self) -> None:
        self._events: list[AuditEvent] = []

    def record(
        self,
        org_id: str,
        actor: str,
        action: str,
        target: str | None = None,
        detail: dict | None = None,
    ) -> None:
        self._events.append(
            AuditEvent(datetime.now(UTC), org_id, actor, action, target, dict(detail or {}))
        )

    def list(self, org_id: str, limit: int = 100) -> list[AuditEvent]:
        mine = [e for e in self._events if e.org_id == org_id]
        return mine[::-1][:limit]

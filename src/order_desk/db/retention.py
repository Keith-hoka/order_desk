"""How long a customer's messages are kept, and taking an org's data out.

An order email carries names, addresses and phone numbers. Once its order is
decided the order itself is what the business needs; the message is not.
`sweep` removes the stored message (attachments included) and the copy of its
text on the item when the decision is older than the retention period. An
item still waiting for a person is never touched, however old.

`export_org` and `delete_org` are for the end of an engagement: everything
held for one org, out as plain data, and then gone.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from order_desk.db.models import Base, InboundEmailRow, ReviewItemRow

REMOVED = "[removed at the end of the retention period]"
DECIDED = ("approved", "rejected")


def sweep(engine: Engine, days: int, now: datetime | None = None) -> dict:
    """Remove the messages of orders decided more than `days` ago."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    stmt = select(ReviewItemRow).where(
        ReviewItemRow.status.in_(DECIDED),
        ReviewItemRow.updated_at < cutoff,
        ReviewItemRow.body != REMOVED,
    )
    with Session(engine) as session, session.begin():
        rows = list(session.scalars(stmt))
        for row in rows:
            if row.inbound_id:
                session.execute(delete(InboundEmailRow).where(InboundEmailRow.id == row.inbound_id))
            row.body, row.documents, row.inbound_id = REMOVED, [], None
    return {"messages": len(rows)}


def _org_tables():
    return [table for table in Base.metadata.sorted_tables if "org_id" in table.c]


def _plain(value):
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    return value.isoformat() if isinstance(value, datetime) else value


def export_org(engine: Engine, org_id: str) -> dict[str, list[dict]]:
    """Every row held for the org, by table; bytes as base64, times as ISO.
    Secrets come out as stored: still sealed under the server's key."""
    with engine.connect() as conn:
        return {
            table.name: [
                {key: _plain(value) for key, value in row._mapping.items()}
                for row in conn.execute(select(table).where(table.c.org_id == org_id))
            ]
            for table in _org_tables()
        }


def delete_org(engine: Engine, org_id: str) -> dict[str, int]:
    """Delete every row held for the org; returns how many, by table."""
    with engine.begin() as conn:
        return {
            table.name: conn.execute(delete(table).where(table.c.org_id == org_id)).rowcount
            for table in reversed(_org_tables())
        }

"""Per-org usage in the database."""

from __future__ import annotations

from sqlalchemy import Engine
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from order_desk.api.metering import Usage, current_period
from order_desk.db.models import UsageRow


class SqlMeteringStore:
    """Accumulation is one upsert statement, so concurrent extractions for the
    same org and period increment atomically instead of reading a stale count."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._insert = postgresql.insert if engine.dialect.name == "postgresql" else sqlite.insert

    def record(
        self, org_id: str, *, input_tokens: int, output_tokens: int, period: str | None = None
    ) -> Usage:
        period = period or current_period()
        stmt = self._insert(UsageRow).values(
            org_id=org_id,
            period=period,
            extractions=1,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[UsageRow.org_id, UsageRow.period],
            set_={
                "extractions": UsageRow.extractions + 1,
                "input_tokens": UsageRow.input_tokens + stmt.excluded.input_tokens,
                "output_tokens": UsageRow.output_tokens + stmt.excluded.output_tokens,
            },
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)
        return self.usage(org_id, period)

    def usage(self, org_id: str, period: str | None = None) -> Usage:
        period = period or current_period()
        with Session(self._engine) as session:
            row = session.get(UsageRow, (org_id, period))
            if row is None:
                return Usage(org_id=org_id, period=period)
            return Usage(
                org_id=org_id,
                period=period,
                extractions=row.extractions,
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
            )

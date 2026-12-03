"""Org -> plan records in the database."""

from __future__ import annotations

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from order_desk.api.tenancy import Org, Plan
from order_desk.db.models import OrgRow


class SqlOrgStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, org_id: str) -> Org | None:
        with Session(self._engine) as session:
            row = session.get(OrgRow, org_id)
            if row is None:
                return None
            return Org(org_id=row.org_id, name=row.name, plan=Plan(row.plan))

    def upsert(self, org: Org) -> Org:
        with Session(self._engine) as session, session.begin():
            session.merge(OrgRow(org_id=org.org_id, name=org.name, plan=org.plan.value))
        return org

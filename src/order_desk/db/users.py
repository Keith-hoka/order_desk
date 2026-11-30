"""Accounts in the database."""

from __future__ import annotations

from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from order_desk.api.users import DuplicateUser, UserRecord, normalize_email
from order_desk.db.models import UserRow


def _record(row: UserRow) -> UserRecord:
    return UserRecord(row.email, row.org_id, row.role)


class SqlUserStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, email: str) -> UserRecord | None:
        with Session(self._engine) as session:
            row = session.get(UserRow, normalize_email(email))
            return _record(row) if row else None

    def password_hash(self, email: str) -> str | None:
        with Session(self._engine) as session:
            row = session.get(UserRow, normalize_email(email))
            return row.password_hash if row else None

    def add(
        self, user: UserRecord, password_hash: str | None, sso: tuple[str, str] | None = None
    ) -> None:
        issuer, subject = sso or (None, None)
        row = UserRow(
            email=user.email,
            password_hash=password_hash,
            org_id=user.org_id,
            role=user.role,
            sso_issuer=issuer,
            sso_subject=subject,
        )
        try:
            with Session(self._engine) as session, session.begin():
                session.add(row)
        except IntegrityError as exc:
            # the primary key is the arbiter: two sign-ups racing for one
            # email cannot both pass a check-then-insert
            raise DuplicateUser(user.email) from exc

    def remove(self, email: str, org_id: str) -> bool:
        with Session(self._engine) as session, session.begin():
            row = session.get(UserRow, normalize_email(email))
            if row is None or row.org_id != org_id:
                return False
            session.delete(row)
            return True

    def list_org(self, org_id: str) -> list[UserRecord]:
        stmt = select(UserRow).where(UserRow.org_id == org_id).order_by(UserRow.email)
        with Session(self._engine) as session:
            return [_record(row) for row in session.scalars(stmt)]

    def find_sso(self, issuer: str, subject: str) -> UserRecord | None:
        stmt = select(UserRow).where(UserRow.sso_issuer == issuer, UserRow.sso_subject == subject)
        with Session(self._engine) as session:
            row = session.scalars(stmt).first()
            return _record(row) if row else None

    def link_sso(self, email: str, issuer: str, subject: str) -> None:
        with Session(self._engine) as session, session.begin():
            row = session.get(UserRow, normalize_email(email))
            row.sso_issuer, row.sso_subject = issuer, subject

    def sso_identity(self, email: str) -> tuple[str, str] | None:
        with Session(self._engine) as session:
            row = session.get(UserRow, normalize_email(email))
            return (row.sso_issuer, row.sso_subject) if row and row.sso_issuer else None

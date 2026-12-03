"""Per-org settings in the database, secrets encrypted at rest."""

from __future__ import annotations

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from order_desk.api.org_settings import (
    EMPTY_ERP,
    EMPTY_MAILBOX,
    NO_CLAIM,
    ClaimChanged,
    DomainTaken,
    SsoClaim,
)
from order_desk.db.crypto import SecretBox
from order_desk.db.models import OrgSettingsRow


def _row(session: Session, org_id: str) -> OrgSettingsRow:
    row = session.get(OrgSettingsRow, org_id)
    if row is None:
        row = OrgSettingsRow(
            org_id=org_id,
            slack_webhook_url_enc="",
            mailbox_host="",
            mailbox_address="",
            mailbox_password_enc="",
            erp_kind="",
            erp_account="",
            erp_key_enc="",
            sso_domain_verified=False,
        )
        session.add(row)
    return row


class SqlOrgSettings:
    """The webhook URL, the mailbox password and the ERP key are Fernet
    tokens in the table; hosts, addresses and account ids are not secrets
    and stay readable."""

    def __init__(self, engine: Engine, box: SecretBox) -> None:
        self._engine = engine
        self._box = box

    def get_webhook(self, org_id: str) -> str:
        with Session(self._engine) as session:
            row = session.get(OrgSettingsRow, org_id)
            return self._box.decrypt_or_unset(row.slack_webhook_url_enc) if row else ""

    def set_webhook(self, org_id: str, url: str) -> None:
        with Session(self._engine) as session, session.begin():
            _row(session, org_id).slack_webhook_url_enc = self._box.encrypt(url)

    def get_mailbox(self, org_id: str) -> dict:
        with Session(self._engine) as session:
            row = session.get(OrgSettingsRow, org_id)
            if row is None:
                return dict(EMPTY_MAILBOX)
            return {
                "host": row.mailbox_host,
                "address": row.mailbox_address,
                "password": self._box.decrypt_or_unset(row.mailbox_password_enc),
            }

    def set_mailbox(self, org_id: str, host: str, address: str, password: str) -> None:
        with Session(self._engine) as session, session.begin():
            row = _row(session, org_id)
            row.mailbox_host = host
            row.mailbox_address = address
            row.mailbox_password_enc = self._box.encrypt(password)

    def get_erp(self, org_id: str) -> dict:
        with Session(self._engine) as session:
            row = session.get(OrgSettingsRow, org_id)
            if row is None:
                return dict(EMPTY_ERP)
            return {
                "kind": row.erp_kind,
                "account": row.erp_account,
                "key": self._box.decrypt_or_unset(row.erp_key_enc),
            }

    def set_erp(self, org_id: str, kind: str, account: str, key: str) -> None:
        with Session(self._engine) as session, session.begin():
            row = _row(session, org_id)
            row.erp_kind, row.erp_account = kind, account
            row.erp_key_enc = self._box.encrypt(key)

    def get_inbound_token_hash(self, org_id: str) -> str:
        with Session(self._engine) as session:
            row = session.get(OrgSettingsRow, org_id)
            return (row.inbound_token_hash or "") if row else ""

    def set_inbound_token_hash(self, org_id: str, token_hash: str) -> None:
        with Session(self._engine) as session, session.begin():
            _row(session, org_id).inbound_token_hash = token_hash or None

    def org_for_inbound_token_hash(self, token_hash: str) -> str | None:
        if not token_hash:
            return None
        stmt = select(OrgSettingsRow.org_id).where(OrgSettingsRow.inbound_token_hash == token_hash)
        with Session(self._engine) as session:
            return session.scalars(stmt).one_or_none()

    def get_sso_claim(self, org_id: str) -> SsoClaim:
        with Session(self._engine) as session:
            row = session.get(OrgSettingsRow, org_id)
            if row is None or not row.sso_domain:
                return NO_CLAIM
            return SsoClaim(row.sso_domain, row.sso_domain_token or "", row.sso_domain_verified)

    def set_sso_claim(self, org_id: str, domain: str, token: str) -> None:
        with Session(self._engine) as session, session.begin():
            row = _row(session, org_id)
            row.sso_domain = domain or None
            row.sso_domain_token = token or None
            row.sso_domain_verified = False

    def verify_sso_claim(self, org_id: str, proven: SsoClaim | None = None) -> None:
        with Session(self._engine) as session, session.begin():
            row = session.get(OrgSettingsRow, org_id, with_for_update=True)
            stored = (row.sso_domain, row.sso_domain_token)
            if proven is not None and stored != (proven.domain, proven.token):
                raise ClaimChanged(row.sso_domain or "")
            holder = session.scalars(self._holder(row.sso_domain)).first()
            if holder not in (None, org_id):
                raise DomainTaken(row.sso_domain)
            row.sso_domain_verified = True

    def org_for_sso_domain(self, domain: str) -> str | None:
        if not domain:
            return None
        with Session(self._engine) as session:
            return session.scalars(self._holder(domain)).first()

    @staticmethod
    def _holder(domain: str):
        return select(OrgSettingsRow.org_id).where(
            OrgSettingsRow.sso_domain == domain, OrgSettingsRow.sso_domain_verified
        )

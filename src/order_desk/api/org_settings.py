"""Per-org settings a customer configures from the UI (currently: the Slack
webhook fulfilment notifies).

Deliberately separate from the OrgStore: that record drives quota enforcement
(and an unknown org is unlimited by design), so storing UI settings there
would silently change a tenant's quota the moment they saved a webhook.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol


class ClaimChanged(Exception):
    """The claim was replaced while its proof was being checked."""


class DomainTaken(Exception):
    """Another org has already proven that SSO domain is theirs."""


@dataclass(frozen=True)
class SsoClaim:
    """An org's claim to an email domain. It routes single-sign-on users to
    the org only once verified: the org published `token` in the domain's DNS."""

    domain: str
    token: str
    verified: bool


EMPTY_MAILBOX = {"host": "", "address": "", "password": ""}
# the org's own system that approved orders are written into: which one,
# the account id it gave the org, and the key that goes with it
EMPTY_ERP = {"kind": "", "account": "", "key": ""}


class OrgSettings(Protocol):
    def get_webhook(self, org_id: str) -> str: ...
    def set_webhook(self, org_id: str, url: str) -> None: ...
    def get_mailbox(self, org_id: str) -> dict: ...
    def set_mailbox(self, org_id: str, host: str, address: str, password: str) -> None: ...
    def get_erp(self, org_id: str) -> dict: ...
    def set_erp(self, org_id: str, kind: str, account: str, key: str) -> None:
        """An empty kind disconnects."""
        ...

    def get_inbound_token_hash(self, org_id: str) -> str: ...
    def set_inbound_token_hash(self, org_id: str, token_hash: str) -> None:
        """Empty turns the org's inbound webhook off."""
        ...

    def org_for_inbound_token_hash(self, token_hash: str) -> str | None: ...
    def get_sso_claim(self, org_id: str) -> SsoClaim: ...
    def set_sso_claim(self, org_id: str, domain: str, token: str) -> None:
        """Ask for an email domain (unverified until proven); empty releases it."""
        ...

    def verify_sso_claim(self, org_id: str, proven: SsoClaim | None = None) -> None:
        """Mark the org's claim proven. `proven` is the claim the DNS check
        was made for: if the stored claim is no longer that one, nothing is
        verified and ClaimChanged is raised. Raises DomainTaken when another
        org has already proven the same domain."""
        ...

    def org_for_sso_domain(self, domain: str) -> str | None:
        """The org that has proven the domain; a pending claim counts for nothing."""
        ...


NO_CLAIM = SsoClaim("", "", False)


def _verified(claims: dict[str, SsoClaim], org_id: str, proven: SsoClaim | None) -> SsoClaim:
    """Shared by the dict-backed stores: one proven claim per domain."""
    claim = claims[org_id]
    if proven is not None and (claim.domain, claim.token) != (proven.domain, proven.token):
        raise ClaimChanged(claim.domain)
    if any(o != org_id and c.verified and c.domain == claim.domain for o, c in claims.items()):
        raise DomainTaken(claim.domain)
    return SsoClaim(claim.domain, claim.token, True)


def _holder(claims: dict[str, SsoClaim], domain: str) -> str | None:
    if not domain:
        return None
    return next((o for o, c in claims.items() if c.verified and c.domain == domain), None)


class InMemoryOrgSettings:
    def __init__(self) -> None:
        self._webhooks: dict[str, str] = {}
        self._mailboxes: dict[str, dict] = {}
        self._erp: dict[str, dict] = {}
        self._inbound: dict[str, str] = {}
        self._sso_claims: dict[str, SsoClaim] = {}

    def get_webhook(self, org_id: str) -> str:
        return self._webhooks.get(org_id, "")

    def set_webhook(self, org_id: str, url: str) -> None:
        self._webhooks[org_id] = url

    def get_mailbox(self, org_id: str) -> dict:
        return self._mailboxes.get(org_id, dict(EMPTY_MAILBOX))

    def set_mailbox(self, org_id: str, host: str, address: str, password: str) -> None:
        self._mailboxes[org_id] = {"host": host, "address": address, "password": password}

    def get_erp(self, org_id: str) -> dict:
        return self._erp.get(org_id, dict(EMPTY_ERP))

    def set_erp(self, org_id: str, kind: str, account: str, key: str) -> None:
        self._erp[org_id] = {"kind": kind, "account": account, "key": key}

    def get_inbound_token_hash(self, org_id: str) -> str:
        return self._inbound.get(org_id, "")

    def set_inbound_token_hash(self, org_id: str, token_hash: str) -> None:
        self._inbound[org_id] = token_hash

    def org_for_inbound_token_hash(self, token_hash: str) -> str | None:
        if not token_hash:
            return None
        return next((org for org, h in self._inbound.items() if h == token_hash), None)

    def get_sso_claim(self, org_id: str) -> SsoClaim:
        return self._sso_claims.get(org_id, NO_CLAIM)

    def set_sso_claim(self, org_id: str, domain: str, token: str) -> None:
        self._sso_claims[org_id] = SsoClaim(domain, token, False)

    def verify_sso_claim(self, org_id: str, proven: SsoClaim | None = None) -> None:
        self._sso_claims[org_id] = _verified(self._sso_claims, org_id, proven)

    def org_for_sso_domain(self, domain: str) -> str | None:
        return _holder(self._sso_claims, domain)


class JsonOrgSettings:
    """File-backed settings so a customer's webhook survives restarts."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        if self.path.exists():
            self._data: dict[str, dict] = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self._data = {}

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")

    def get_webhook(self, org_id: str) -> str:
        return self._data.get(org_id, {}).get("slack_webhook_url", "")

    def set_webhook(self, org_id: str, url: str) -> None:
        self._data.setdefault(org_id, {})["slack_webhook_url"] = url
        self._persist()

    def get_mailbox(self, org_id: str) -> dict:
        return self._data.get(org_id, {}).get("mailbox", dict(EMPTY_MAILBOX))

    def set_mailbox(self, org_id: str, host: str, address: str, password: str) -> None:
        # demo-grade plaintext at rest; a production deployment would encrypt
        # this file or hold the secret in a vault
        self._data.setdefault(org_id, {})["mailbox"] = {
            "host": host,
            "address": address,
            "password": password,
        }
        self._persist()

    def get_erp(self, org_id: str) -> dict:
        return self._data.get(org_id, {}).get("erp", dict(EMPTY_ERP))

    def set_erp(self, org_id: str, kind: str, account: str, key: str) -> None:
        # plaintext at rest, like the mailbox password: the file store is for demos
        self._data.setdefault(org_id, {})["erp"] = {"kind": kind, "account": account, "key": key}
        self._persist()

    def get_inbound_token_hash(self, org_id: str) -> str:
        return self._data.get(org_id, {}).get("inbound_token_hash", "")

    def set_inbound_token_hash(self, org_id: str, token_hash: str) -> None:
        self._data.setdefault(org_id, {})["inbound_token_hash"] = token_hash
        self._persist()

    def org_for_inbound_token_hash(self, token_hash: str) -> str | None:
        if not token_hash:
            return None
        return next(
            (org for org, s in self._data.items() if s.get("inbound_token_hash") == token_hash),
            None,
        )

    def _claims(self) -> dict[str, SsoClaim]:
        return {
            org: SsoClaim(**s["sso_claim"]) for org, s in self._data.items() if "sso_claim" in s
        }

    def get_sso_claim(self, org_id: str) -> SsoClaim:
        return self._claims().get(org_id, NO_CLAIM)

    def set_sso_claim(self, org_id: str, domain: str, token: str) -> None:
        self._data.setdefault(org_id, {})["sso_claim"] = asdict(SsoClaim(domain, token, False))
        self._persist()

    def verify_sso_claim(self, org_id: str, proven: SsoClaim | None = None) -> None:
        self._data[org_id]["sso_claim"] = asdict(_verified(self._claims(), org_id, proven))
        self._persist()

    def org_for_sso_domain(self, domain: str) -> str | None:
        return _holder(self._claims(), domain)

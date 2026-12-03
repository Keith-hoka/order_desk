"""Human accounts (Phase 12): the API owns identity.

The review UI used to keep its own user database. One identity store means
the org a person belongs to, the role they hold, and the audit trail that
names them all come from the same place. A store holds records and password
hashes; hashing and checking are functions here, so an existing hash (an
imported account) and a fresh password travel the same path.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

import bcrypt

from order_desk.api.tenancy import DEMO_ORG_ID

BCRYPT_ROUNDS = 12
# bcrypt reads at most 72 bytes; longer input is rejected, not truncated
MAX_PASSWORD_BYTES = 72
MIN_PASSWORD_CHARS = 8

# demo accounts for the no-database mode and the demo reset script; the
# password is public (README), so this hash protects nothing
DEMO_PASSWORD_HASH = "$2b$10$xlFGAZWiPz94c4qZ4ZaKM.M056/B2o.yO7M901w4yeTbpntxKux2K"
DEMO_USERS = (
    ("demo-admin@order-desk.test", "admin"),
    ("demo-reviewer@order-desk.test", "reviewer"),
)


@dataclass(frozen=True)
class UserRecord:
    email: str
    org_id: str
    role: str  # "admin" | "reviewer"


class DuplicateUser(Exception):
    """The email already has an account."""


class UserStore(Protocol):
    def get(self, email: str) -> UserRecord | None: ...
    def password_hash(self, email: str) -> str | None: ...
    def add(
        self, user: UserRecord, password_hash: str | None, sso: tuple[str, str] | None = None
    ) -> None:
        """Insert; raises DuplicateUser when the email is taken. `sso` is the
        (issuer, subject) of the identity that signs this account in."""
        ...

    def find_sso(self, issuer: str, subject: str) -> UserRecord | None: ...
    def sso_identity(self, email: str) -> tuple[str, str] | None: ...
    def link_sso(self, email: str, issuer: str, subject: str) -> None: ...

    def remove(self, email: str, org_id: str) -> bool: ...
    def list_org(self, org_id: str) -> list[UserRecord]: ...


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode()


def check_password(password: str, password_hash: str | None) -> bool:
    """False for a wrong password, an SSO-only account, or an overlong input."""
    if not password_hash or len(password.encode()) > MAX_PASSWORD_BYTES:
        return False
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def register(store: UserStore, email: str, password: str, org_id: str, role: str) -> UserRecord:
    user = UserRecord(normalize_email(email), org_id, role)
    store.add(user, hash_password(password))
    return user


def authenticate(store: UserStore, email: str, password: str) -> UserRecord | None:
    email = normalize_email(email)
    if not check_password(password, store.password_hash(email)):
        return None
    return store.get(email)


def new_org_id() -> str:
    """A newly registered user founds their own org."""
    return f"org-{uuid.uuid4().hex[:8]}"


def seed_demo_users(store: UserStore) -> None:
    """Add the two demo accounts if absent. Never called on a real database
    except by the demo reset script, which says so."""
    for email, role in DEMO_USERS:
        if store.get(email) is None:
            store.add(UserRecord(email, DEMO_ORG_ID, role), DEMO_PASSWORD_HASH)


class InMemoryUserStore:
    """Dev/test accounts: gone on restart."""

    def __init__(self) -> None:
        self._users: dict[str, tuple[UserRecord, str | None]] = {}
        self._sso: dict[tuple[str, str], str] = {}

    def get(self, email: str) -> UserRecord | None:
        entry = self._users.get(normalize_email(email))
        return entry[0] if entry else None

    def password_hash(self, email: str) -> str | None:
        entry = self._users.get(normalize_email(email))
        return entry[1] if entry else None

    def add(
        self, user: UserRecord, password_hash: str | None, sso: tuple[str, str] | None = None
    ) -> None:
        if user.email in self._users:
            raise DuplicateUser(user.email)
        self._users[user.email] = (user, password_hash)
        if sso is not None:
            self._sso[sso] = user.email

    def find_sso(self, issuer: str, subject: str) -> UserRecord | None:
        email = self._sso.get((issuer, subject))
        return self.get(email) if email else None

    def sso_identity(self, email: str) -> tuple[str, str] | None:
        email = normalize_email(email)
        return next((identity for identity, e in self._sso.items() if e == email), None)

    def link_sso(self, email: str, issuer: str, subject: str) -> None:
        self._sso[(issuer, subject)] = normalize_email(email)

    def remove(self, email: str, org_id: str) -> bool:
        user = self.get(email)
        if user is None or user.org_id != org_id:
            return False
        del self._users[user.email]
        return True

    def list_org(self, org_id: str) -> list[UserRecord]:
        return sorted(
            (u for u, _ in self._users.values() if u.org_id == org_id), key=lambda u: u.email
        )

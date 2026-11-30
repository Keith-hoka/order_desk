"""Bring the pre-database files into the database: a one-off, at cut-over.

Insert-only by primary key. A row the database already holds is left exactly
as it is, so a second run -- or a run after people have worked in the
database -- never overwrites a later decision. What a rerun can undo is a
deletion: a row removed from the database since the first run is still in the
old file and would come back. Run it once.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from order_desk.api.org_settings import EMPTY_MAILBOX
from order_desk.api.review_store import item_from_dict
from order_desk.api.users import DEMO_USERS, UserRecord, normalize_email
from order_desk.db.crypto import SecretBox
from order_desk.db.models import OrgSettingsRow
from order_desk.db.review_store import SqlReviewStore
from order_desk.db.users import SqlUserStore


def _import_items(engine: Engine, queue_json: Path) -> int:
    store = SqlReviewStore(engine)
    added = 0
    for record in json.loads(queue_json.read_text(encoding="utf-8")):
        if store.get_item(record["id"]) is None:
            store.add_item(item_from_dict(record))
            added += 1
    return added


def _import_settings(engine: Engine, box: SecretBox, settings_json: Path) -> int:
    """The file held the webhook and the mailbox password in plaintext; they
    are encrypted on the way in."""
    saved = json.loads(settings_json.read_text(encoding="utf-8"))
    added = 0
    with Session(engine) as session, session.begin():
        for org_id, settings in saved.items():
            if session.get(OrgSettingsRow, org_id) is not None:
                continue
            mailbox = settings.get("mailbox", EMPTY_MAILBOX)
            session.add(
                OrgSettingsRow(
                    org_id=org_id,
                    slack_webhook_url_enc=box.encrypt(settings.get("slack_webhook_url", "")),
                    mailbox_host=mailbox["host"],
                    mailbox_address=mailbox["address"],
                    mailbox_password_enc=box.encrypt(mailbox["password"]),
                )
            )
            added += 1
    return added


def _import_users(engine: Engine, users_db: Path) -> int:
    """The web app's SQLite accounts; their bcrypt hashes move as they are,
    so everyone keeps their password. The two demo accounts, which the old
    web app seeded into every users.db, stay behind: their password is public."""
    demo = {email for email, _ in DEMO_USERS}
    with closing(sqlite3.connect(f"file:{users_db}?mode=ro", uri=True)) as source:
        rows = source.execute("SELECT email, password_hash, org_id, role FROM users").fetchall()
    store = SqlUserStore(engine)
    added = 0
    for email, password_hash, org_id, role in rows:
        if normalize_email(email) not in demo and store.get(email) is None:
            store.add(UserRecord(normalize_email(email), org_id, role), password_hash)
            added += 1
    return added


def import_legacy(
    engine: Engine,
    box: SecretBox,
    *,
    queue_json: Path | None = None,
    settings_json: Path | None = None,
    users_db: Path | None = None,
) -> dict[str, int]:
    """Insert what the database does not hold yet; return how many of each.

    A source that is not given is skipped.
    """
    return {
        "review_items": _import_items(engine, queue_json) if queue_json else 0,
        "org_settings": _import_settings(engine, box, settings_json) if settings_json else 0,
        "users": _import_users(engine, users_db) if users_db else 0,
    }

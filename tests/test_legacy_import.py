"""The one-off move from the pre-database files into the database."""

import json
import sqlite3
from pathlib import Path

import pytest
from db_backends import fresh_engine, sql_urls
from sqlalchemy import text

from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.api.users import DEMO_PASSWORD_HASH, authenticate
from order_desk.db.crypto import SecretBox
from order_desk.db.legacy_import import import_legacy
from order_desk.db.org_settings import SqlOrgSettings
from order_desk.db.review_store import SqlReviewStore
from order_desk.db.users import SqlUserStore
from order_desk.review.priority import ReviewStatus

WEBHOOK = "https://hooks.slack.com/services/T0AAA/B0BBB/topsecretpart"
PASSWORD = "app-password-topsecret"
BOX = SecretBox("test key")


def _item(item_id: str, **extra) -> dict:
    return {
        "id": item_id,
        "subject": f"order {item_id}",
        "body": "body",
        "extraction": {"customer_po_text": "PO-1", "line_items": []},
        "field_flags": [
            {
                "path": "customer_po_text",
                "raw_confidence": 0.88,
                "calibrated_confidence": 0.65,
                "in_band": True,
            }
        ],
        "asks": [],
        "violations": [],
        "priority": 1.0,
        "status": "pending",
        **extra,
    }


@pytest.fixture
def legacy(tmp_path: Path) -> dict[str, Path]:
    """The three files the pre-database app kept its state in."""
    queue = tmp_path / "review_queue.json"
    queue.write_text(
        json.dumps(
            [
                _item("EXC-0001"),  # the committed seed predates tenancy: no org_id
                _item(
                    "EXC-AB12CD",
                    org_id="org-b",
                    status="edited",
                    edits={"customer_po_text": "PO-2"},
                    fulfillment={"submitted": True, "order_id": "ORD-1", "reason": "submitted"},
                ),
            ]
        )
    )
    settings = tmp_path / "org_settings.json"
    settings.write_text(
        json.dumps(
            {
                "org-a": {
                    "slack_webhook_url": WEBHOOK,
                    "mailbox": {
                        "host": "imap.a.test",
                        "address": "orders@a.test",
                        "password": PASSWORD,
                    },
                },
                "org-b": {"slack_webhook_url": ""},
            }
        )
    )
    users = tmp_path / "users.db"
    con = sqlite3.connect(users)
    con.execute(
        "CREATE TABLE users (email TEXT PRIMARY KEY, password_hash TEXT NOT NULL,"
        " org_id TEXT NOT NULL, role TEXT NOT NULL)"
    )
    con.executemany(
        "INSERT INTO users VALUES (?, ?, ?, ?)",
        [
            ("admin@a.test", DEMO_PASSWORD_HASH, "org-a", "admin"),
            ("reviewer@a.test", DEMO_PASSWORD_HASH, "org-a", "reviewer"),
        ],
    )
    con.commit()
    con.close()
    return {"queue_json": queue, "settings_json": settings, "users_db": users}


@pytest.fixture(params=sql_urls(), ids=lambda url: url.split(":")[0])
def engine(request):
    return fresh_engine(request.param)


def test_import_brings_items_settings_and_users_across(engine, legacy) -> None:
    counts = import_legacy(engine, BOX, **legacy)

    assert counts == {"review_items": 2, "org_settings": 2, "users": 2}

    store = SqlReviewStore(engine)
    assert store.get_item("EXC-0001").org_id == DEMO_ORG_ID
    live = store.get_item("EXC-AB12CD", "org-b")
    assert live.status == ReviewStatus.EDITED
    assert live.edits == {"customer_po_text": "PO-2"}
    assert live.fulfillment["order_id"] == "ORD-1"

    settings = SqlOrgSettings(engine, BOX)
    assert settings.get_webhook("org-a") == WEBHOOK
    assert settings.get_mailbox("org-a") == {
        "host": "imap.a.test",
        "address": "orders@a.test",
        "password": PASSWORD,
    }
    assert settings.get_webhook("org-b") == ""

    users = SqlUserStore(engine)
    assert [(u.email, u.role) for u in users.list_org("org-a")] == [
        ("admin@a.test", "admin"),
        ("reviewer@a.test", "reviewer"),
    ]


def test_an_imported_account_signs_in_with_its_old_password(engine, legacy) -> None:
    """The web hashed with bcryptjs; the API checks the same hash."""
    import_legacy(engine, BOX, **legacy)

    assert authenticate(SqlUserStore(engine), "admin@a.test", "demo1234").org_id == "org-a"


def test_imported_secrets_are_encrypted_at_rest(engine, legacy) -> None:
    import_legacy(engine, BOX, **legacy)

    with engine.connect() as conn:
        webhook, password = conn.execute(
            text(
                "SELECT slack_webhook_url_enc, mailbox_password_enc"
                " FROM org_settings WHERE org_id = 'org-a'"
            )
        ).one()
    assert webhook and WEBHOOK not in webhook
    assert password and PASSWORD not in password


def test_a_second_run_inserts_nothing(engine, legacy) -> None:
    import_legacy(engine, BOX, **legacy)

    assert import_legacy(engine, BOX, **legacy) == {
        "review_items": 0,
        "org_settings": 0,
        "users": 0,
    }
    assert len(SqlReviewStore(engine).list_items()) == 2


def test_a_second_run_leaves_later_work_untouched(engine, legacy) -> None:
    """What people did in the database after the cut-over outranks the old
    files: a rerun must not put a pending item, an old webhook or an old
    mailbox back."""
    import_legacy(engine, BOX, **legacy)
    store = SqlReviewStore(engine)
    settings = SqlOrgSettings(engine, BOX)
    store.submit_review("EXC-0001", ReviewStatus.REJECTED, {})
    settings.set_webhook("org-a", "")
    settings.set_mailbox("org-a", "imap.new.test", "new@a.test", "new-password")

    import_legacy(engine, BOX, **legacy)

    assert store.get_item("EXC-0001").status == ReviewStatus.REJECTED
    assert settings.get_webhook("org-a") == ""
    assert settings.get_mailbox("org-a")["address"] == "new@a.test"


def test_a_source_that_is_not_given_is_skipped(engine, legacy) -> None:
    counts = import_legacy(engine, BOX, queue_json=legacy["queue_json"])

    assert counts == {"review_items": 2, "org_settings": 0, "users": 0}


def test_the_public_demo_accounts_are_not_imported(engine, legacy) -> None:
    """The old web app seeded them into every users.db; an account whose
    password is in the README does not belong in a real database."""
    con = sqlite3.connect(legacy["users_db"])
    con.execute(
        "INSERT INTO users VALUES (?, ?, ?, ?)",
        ("demo-admin@order-desk.test", DEMO_PASSWORD_HASH, DEMO_ORG_ID, "admin"),
    )
    con.commit()
    con.close()

    counts = import_legacy(engine, BOX, **legacy)

    assert counts["users"] == 2
    assert SqlUserStore(engine).get("demo-admin@order-desk.test") is None

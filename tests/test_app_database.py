"""The app on a database: DATABASE_URL moves every store into it."""

import os

import pytest
from db_backends import empty_engine
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from order_desk.api.app import create_app
from order_desk.api.auth import issue_token
from order_desk.api.config import Settings
from order_desk.review.priority import ReviewItem

SECRET = "app-database-test-secret-32-bytes-ok!"
ADMIN = ["review:read", "review:write", "org:admin"]


@pytest.fixture(params=["sqlite", "postgres"])
def db_url(request, tmp_path) -> str:
    """A URL for an empty database: a fresh SQLite file, or the test Postgres."""
    if request.param == "sqlite":
        return f"sqlite:///{tmp_path / 'app.db'}"
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    empty_engine(url).dispose()
    return url


def _settings(url: str, **overrides) -> Settings:
    values = {
        "adapter_model": "x",
        "vllm_base_url": "",
        "vllm_api_key": "EMPTY",
        "jwt_secret": SECRET,
        "database_url": url,
    }
    return Settings(**{**values, **overrides})


def _auth(scopes=("review:read", "review:write"), org_id="org-demo"):
    token = issue_token(SECRET, "tester", org_id=org_id, scopes=list(scopes))
    return {"Authorization": f"Bearer {token}"}


def _item(item_id: str) -> ReviewItem:
    return ReviewItem(
        id=item_id,
        subject="s",
        body="b",
        extraction=None,
        field_flags=[],
        asks=[],
        violations=[],
        priority=1.0,
    )


def test_queue_is_served_from_the_database(db_url: str) -> None:
    app = create_app(_settings(db_url))
    app.state.review_store.add_item(_item("x"))
    ids = [it["id"] for it in TestClient(app).get("/exceptions", headers=_auth()).json()]
    assert ids == ["x"]


def test_review_survives_an_app_restart(db_url: str) -> None:
    first = TestClient(create_app(_settings(db_url)))
    first.app.state.review_store.add_item(_item("x"))
    first.post(
        "/exceptions/x/review",
        headers=_auth(),
        json={"action": "edited", "edits": {"buyer_name_text": "Dana"}},
    )
    first.app.state.db_engine.dispose()

    restarted = TestClient(create_app(_settings(db_url)))  # a new process, same database
    got = restarted.get("/exceptions/x", headers=_auth()).json()
    assert got["status"] == "edited"
    assert got["edits"] == {"buyer_name_text": "Dana"}


def test_org_settings_survive_an_app_restart(db_url: str) -> None:
    first = TestClient(create_app(_settings(db_url)))
    first.put(
        "/org/slack-webhook",
        headers=_auth(ADMIN),
        json={"url": "https://hooks.slack.com/services/T0/B0/secret"},
    )
    first.app.state.db_engine.dispose()

    restarted = TestClient(create_app(_settings(db_url)))
    assert restarted.get("/org/slack-webhook", headers=_auth()).json()["configured"] is True


def test_usage_is_metered_in_the_database(db_url: str) -> None:
    app = create_app(_settings(db_url))
    app.state.metering.record("org-demo", input_tokens=10, output_tokens=2, period="2026-12")
    app.state.db_engine.dispose()

    restarted = create_app(_settings(db_url))
    assert restarted.state.metering.usage("org-demo", "2026-12").extractions == 1


def test_migrations_run_at_startup(db_url: str) -> None:
    app = create_app(_settings(db_url))
    assert "alembic_version" in inspect(app.state.db_engine).get_table_names()


def test_auto_migrate_can_be_turned_off(db_url: str) -> None:
    """Multi-replica deploys migrate once as a release step, not per replica."""
    app = create_app(_settings(db_url, db_auto_migrate=False))
    assert inspect(app.state.db_engine).get_table_names() == []


def test_database_without_key_material_refuses_to_start(db_url: str) -> None:
    """With no key, org secrets would land in the database in plaintext."""
    with pytest.raises(RuntimeError, match="SETTINGS_ENCRYPTION_KEY"):
        create_app(_settings(db_url, jwt_secret=""))


def test_dedicated_encryption_key_is_used_when_set(db_url: str) -> None:
    first = TestClient(create_app(_settings(db_url, settings_encryption_key="key-one")))
    first.put(
        "/org/slack-webhook",
        headers=_auth(ADMIN),
        json={"url": "https://hooks.slack.com/services/T0/B0/secret"},
    )
    first.app.state.db_engine.dispose()

    # same JWT secret, same dedicated key: readable
    same = TestClient(create_app(_settings(db_url, settings_encryption_key="key-one")))
    assert same.get("/org/slack-webhook", headers=_auth()).json()["configured"] is True

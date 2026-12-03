"""Org settings in the database, and the box that keeps their secrets sealed."""

import pytest
from cryptography.fernet import InvalidToken
from db_backends import fresh_engine, sql_urls
from sqlalchemy import text

from order_desk.api.org_settings import EMPTY_ERP, EMPTY_MAILBOX, InMemoryOrgSettings
from order_desk.db.crypto import SecretBox
from order_desk.db.org_settings import SqlOrgSettings

WEBHOOK = "https://hooks.slack.com/services/T0AAA/B0BBB/topsecretpart"
PASSWORD = "app-password-topsecret"
ERP_KEY = "erp-api-key-topsecret"


def test_secret_box_round_trips() -> None:
    box = SecretBox("key material")
    assert box.decrypt(box.encrypt(WEBHOOK)) == WEBHOOK


def test_secret_box_token_is_not_the_plaintext() -> None:
    assert WEBHOOK not in SecretBox("key material").encrypt(WEBHOOK)


def test_secret_box_keeps_empty_empty() -> None:
    """An unset setting stays recognisably unset, not an opaque token."""
    box = SecretBox("key material")
    assert box.encrypt("") == ""
    assert box.decrypt("") == ""


def test_secret_box_rejects_the_wrong_key() -> None:
    token = SecretBox("one key").encrypt(WEBHOOK)
    with pytest.raises(InvalidToken):
        SecretBox("another key").decrypt(token)


def test_secret_box_needs_key_material() -> None:
    with pytest.raises(ValueError):
        SecretBox("")


def _memory():
    return InMemoryOrgSettings()


def _sql(url: str):
    return lambda: SqlOrgSettings(fresh_engine(url), SecretBox("test key"))


ALL = [
    pytest.param(_memory, id="memory"),
    *[pytest.param(_sql(url), id=f"sql-{url.split(':')[0]}") for url in sql_urls()],
]


@pytest.mark.parametrize("make", ALL)
def test_webhook_round_trips_and_clears(make) -> None:
    settings = make()
    assert settings.get_webhook("org-a") == ""
    settings.set_webhook("org-a", WEBHOOK)
    assert settings.get_webhook("org-a") == WEBHOOK
    settings.set_webhook("org-a", "")
    assert settings.get_webhook("org-a") == ""


@pytest.mark.parametrize("make", ALL)
def test_mailbox_round_trips_and_clears(make) -> None:
    settings = make()
    assert settings.get_mailbox("org-a") == EMPTY_MAILBOX
    settings.set_mailbox("org-a", "imap.x.com", "a@x.com", PASSWORD)
    assert settings.get_mailbox("org-a") == {
        "host": "imap.x.com",
        "address": "a@x.com",
        "password": PASSWORD,
    }
    settings.set_mailbox("org-a", "", "", "")
    assert settings.get_mailbox("org-a") == EMPTY_MAILBOX


@pytest.mark.parametrize("make", ALL)
def test_settings_are_per_org(make) -> None:
    settings = make()
    settings.set_webhook("org-a", WEBHOOK)
    settings.set_mailbox("org-a", "imap.x.com", "a@x.com", PASSWORD)
    assert settings.get_webhook("org-b") == ""
    assert settings.get_mailbox("org-b") == EMPTY_MAILBOX


@pytest.mark.parametrize("make", ALL)
def test_setting_one_keeps_the_other(make) -> None:
    settings = make()
    settings.set_webhook("org-a", WEBHOOK)
    settings.set_mailbox("org-a", "imap.x.com", "a@x.com", PASSWORD)
    assert settings.get_webhook("org-a") == WEBHOOK


@pytest.mark.parametrize("url", sql_urls())
def test_secrets_are_not_stored_in_plaintext(url: str) -> None:
    engine = fresh_engine(url)
    settings = SqlOrgSettings(engine, SecretBox("test key"))
    settings.set_webhook("org-a", WEBHOOK)
    settings.set_mailbox("org-a", "imap.x.com", "a@x.com", PASSWORD)
    with engine.connect() as conn:
        stored = str(conn.execute(text("SELECT * FROM org_settings")).fetchall())
    assert "topsecret" not in stored
    assert "imap.x.com" in stored  # host and address are not secrets


@pytest.mark.parametrize("url", sql_urls())
def test_settings_survive_a_new_store_on_the_same_database(url: str) -> None:
    engine = fresh_engine(url)
    SqlOrgSettings(engine, SecretBox("test key")).set_webhook("org-a", WEBHOOK)
    assert SqlOrgSettings(engine, SecretBox("test key")).get_webhook("org-a") == WEBHOOK


@pytest.mark.parametrize("make", ALL)
def test_inbound_token_hash_round_trips_and_clears(make) -> None:
    settings = make()
    assert settings.get_inbound_token_hash("org-a") == ""
    settings.set_inbound_token_hash("org-a", "hash-1")
    assert settings.get_inbound_token_hash("org-a") == "hash-1"
    settings.set_inbound_token_hash("org-a", "")
    assert settings.get_inbound_token_hash("org-a") == ""
    assert settings.org_for_inbound_token_hash("hash-1") is None


@pytest.mark.parametrize("make", ALL)
def test_org_is_found_by_its_inbound_token_hash(make) -> None:
    settings = make()
    settings.set_inbound_token_hash("org-a", "hash-a")
    settings.set_inbound_token_hash("org-b", "hash-b")
    assert settings.org_for_inbound_token_hash("hash-b") == "org-b"


@pytest.mark.parametrize("make", ALL)
def test_unknown_or_empty_inbound_token_hash_finds_no_org(make) -> None:
    settings = make()
    settings.set_webhook("org-a", WEBHOOK)  # a settings row with no token
    assert settings.org_for_inbound_token_hash("nope") is None
    assert settings.org_for_inbound_token_hash("") is None


@pytest.mark.parametrize("make", ALL)
def test_setting_a_webhook_keeps_the_inbound_token(make) -> None:
    settings = make()
    settings.set_inbound_token_hash("org-a", "hash-a")
    settings.set_webhook("org-a", WEBHOOK)
    assert settings.get_inbound_token_hash("org-a") == "hash-a"
    assert settings.get_webhook("org-a") == WEBHOOK


def test_json_settings_keep_the_inbound_token_hash(tmp_path) -> None:
    from order_desk.api.org_settings import JsonOrgSettings

    path = tmp_path / "settings.json"
    JsonOrgSettings(path).set_inbound_token_hash("org-a", "hash-a")
    again = JsonOrgSettings(path)
    assert again.org_for_inbound_token_hash("hash-a") == "org-a"
    assert again.org_for_inbound_token_hash("") is None


@pytest.mark.parametrize("url", sql_urls())
def test_a_secret_sealed_under_another_key_reads_as_unset(url: str) -> None:
    """After a key change the old secrets cannot be read; the org must be able
    to open its settings and enter them again, not meet a server error."""
    engine = fresh_engine(url)
    old = SqlOrgSettings(engine, SecretBox("old key"))
    old.set_webhook("org-a", WEBHOOK)
    old.set_mailbox("org-a", "imap.x.com", "a@x.com", PASSWORD)

    new = SqlOrgSettings(engine, SecretBox("new key"))

    assert new.get_webhook("org-a") == ""
    assert new.get_mailbox("org-a")["password"] == ""


@pytest.mark.parametrize("make", ALL)
def test_the_erp_connection_round_trips_and_clears(make) -> None:
    settings = make()
    assert settings.get_erp("org-a") == EMPTY_ERP
    settings.set_erp("org-a", "unleashed", "api-id-123", ERP_KEY)
    assert settings.get_erp("org-a") == {
        "kind": "unleashed",
        "account": "api-id-123",
        "key": ERP_KEY,
    }
    assert settings.get_erp("org-b") == EMPTY_ERP
    settings.set_erp("org-a", "", "", "")
    assert settings.get_erp("org-a") == EMPTY_ERP


@pytest.mark.parametrize("url", sql_urls())
def test_the_erp_key_is_not_stored_in_plaintext(url: str) -> None:
    engine = fresh_engine(url)
    settings = SqlOrgSettings(engine, SecretBox("test key"))
    settings.set_erp("org-a", "unleashed", "api-id-123", ERP_KEY)
    with engine.connect() as conn:
        stored = str(conn.execute(text("SELECT * FROM org_settings")).fetchall())
    assert "topsecret" not in stored
    assert "api-id-123" in stored  # the id is not the secret

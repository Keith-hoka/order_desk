"""The per-org inbound webhook token: shown once, stored only as a hash."""

from builders import ADMIN, REVIEWER, auth, make_client

from order_desk.api.review_routes import hash_inbound_token


def _rotate(client, **kw):
    return client.post("/org/inbound-token", headers=auth(ADMIN, **kw))


def test_rotate_returns_the_token_once_and_its_url() -> None:
    client = make_client()

    resp = _rotate(client)

    assert resp.status_code == 200
    body = resp.json()
    assert len(body["token"]) >= 40
    assert body["url"] == f"http://testserver/inbound/{body['token']}"


def test_status_never_shows_the_token() -> None:
    client = make_client()
    assert client.get("/org/inbound-token", headers=auth(REVIEWER)).json() == {"configured": False}

    token = _rotate(client).json()["token"]

    status = client.get("/org/inbound-token", headers=auth(REVIEWER))
    assert status.json() == {"configured": True}
    assert token not in status.text


def test_only_the_hash_is_stored() -> None:
    client = make_client()

    token = _rotate(client).json()["token"]

    stored = client.app.state.org_settings.get_inbound_token_hash("org-a")
    assert stored == hash_inbound_token(token)
    assert token not in stored


def test_rotating_again_replaces_the_token() -> None:
    client = make_client()
    old = _rotate(client).json()["token"]

    new = _rotate(client).json()["token"]

    settings = client.app.state.org_settings
    assert new != old
    assert settings.org_for_inbound_token_hash(hash_inbound_token(old)) is None
    assert settings.org_for_inbound_token_hash(hash_inbound_token(new)) == "org-a"


def test_clearing_turns_the_webhook_off() -> None:
    client = make_client()
    token = _rotate(client).json()["token"]

    resp = client.delete("/org/inbound-token", headers=auth(ADMIN))

    assert resp.json() == {"configured": False}
    settings = client.app.state.org_settings
    assert settings.org_for_inbound_token_hash(hash_inbound_token(token)) is None


def test_a_reviewer_cannot_rotate_or_clear() -> None:
    client = make_client()

    assert client.post("/org/inbound-token", headers=auth(REVIEWER)).status_code == 403
    assert client.delete("/org/inbound-token", headers=auth(REVIEWER)).status_code == 403


def test_rotation_is_audited_without_the_token() -> None:
    client = make_client()

    token = _rotate(client, sub="admin@a.test").json()["token"]
    client.delete("/org/inbound-token", headers=auth(ADMIN, sub="admin@a.test"))

    events = client.get("/org/audit", headers=auth(ADMIN))
    assert [e["action"] for e in events.json()] == [
        "settings.inbound_token.cleared",
        "settings.inbound_token.rotated",
    ]
    assert token not in events.text


def test_public_api_url_shapes_the_returned_url() -> None:
    from dataclasses import replace

    client = make_client()
    client.app.state.settings = replace(
        client.app.state.settings, public_api_url="https://api.example.com/"
    )

    body = _rotate(client).json()

    assert body["url"] == f"https://api.example.com/inbound/{body['token']}"

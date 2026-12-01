"""Identity lives in the API: sign-in, sign-up and membership."""

from dataclasses import replace

import pytest
from builders import ADMIN, REVIEWER, SECRET, SERVICE, auth, make_client
from db_backends import fresh_engine, sql_urls
from fastapi.testclient import TestClient

import order_desk.api.users as users_module
from order_desk.api.app import create_app
from order_desk.api.config import Settings
from order_desk.api.users import (
    DuplicateUser,
    InMemoryUserStore,
    UserRecord,
    authenticate,
    check_password,
    register,
    seed_demo_users,
)
from order_desk.db.users import SqlUserStore

# written by the web's bcryptjs (cost 10) for this password
BCRYPTJS_HASH = "$2b$10$e2Xwwi5N5BXLriZD/mDUW.eCzQPTOmAc.NJi2QUiOcP7t9PAK6DmK"
BCRYPTJS_PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def fast_hashing(monkeypatch) -> None:
    monkeypatch.setattr(users_module, "BCRYPT_ROUNDS", 4)


# --- password checking ---


def test_bcryptjs_hash_verifies() -> None:
    """Accounts created by the old web store must survive the move."""
    assert check_password(BCRYPTJS_PASSWORD, BCRYPTJS_HASH)
    assert not check_password("not the password", BCRYPTJS_HASH)


def test_account_without_a_password_never_verifies() -> None:
    assert not check_password("anything", None)


def test_overlong_password_is_wrong_not_an_error() -> None:
    assert not check_password("x" * 100, BCRYPTJS_HASH)


# --- the store: one contract for every implementation ---


def _sql(url: str):
    return lambda: SqlUserStore(fresh_engine(url))


STORES = [
    pytest.param(InMemoryUserStore, id="memory"),
    *[pytest.param(_sql(url), id=f"sql-{url.split(':')[0]}") for url in sql_urls()],
]


@pytest.mark.parametrize("make", STORES)
def test_register_then_authenticate(make) -> None:
    store = make()
    created = register(store, "Ann@A.test", "password-1", "org-a", "admin")
    assert created == UserRecord("ann@a.test", "org-a", "admin")
    assert authenticate(store, "ann@a.test", "password-1") == created
    assert authenticate(store, "ANN@a.test", "password-1") == created
    assert authenticate(store, "ann@a.test", "wrong-password") is None
    assert authenticate(store, "nobody@a.test", "password-1") is None


@pytest.mark.parametrize("make", STORES)
def test_duplicate_email_is_refused(make) -> None:
    store = make()
    register(store, "ann@a.test", "password-1", "org-a", "admin")
    with pytest.raises(DuplicateUser):
        register(store, "ANN@a.test", "password-2", "org-b", "reviewer")
    assert store.get("ann@a.test").org_id == "org-a"


@pytest.mark.parametrize("make", STORES)
def test_existing_hash_is_stored_as_is(make) -> None:
    store = make()
    store.add(UserRecord("old@a.test", "org-a", "reviewer"), BCRYPTJS_HASH)
    assert authenticate(store, "old@a.test", BCRYPTJS_PASSWORD) is not None


@pytest.mark.parametrize("make", STORES)
def test_list_is_org_scoped_and_sorted(make) -> None:
    store = make()
    register(store, "zed@a.test", "password-1", "org-a", "reviewer")
    register(store, "ann@a.test", "password-1", "org-a", "admin")
    register(store, "bob@b.test", "password-1", "org-b", "admin")
    assert [u.email for u in store.list_org("org-a")] == ["ann@a.test", "zed@a.test"]


@pytest.mark.parametrize("make", STORES)
def test_remove_is_org_scoped(make) -> None:
    store = make()
    register(store, "ann@a.test", "password-1", "org-a", "reviewer")
    assert store.remove("ann@a.test", "org-b") is False
    assert store.get("ann@a.test") is not None
    assert store.remove("ann@a.test", "org-a") is True
    assert store.get("ann@a.test") is None


@pytest.mark.parametrize("make", STORES)
def test_demo_seed_is_idempotent_and_signs_in(make) -> None:
    store = make()
    seed_demo_users(store)
    seed_demo_users(store)
    assert len(store.list_org("org-demo")) == 2
    admin = authenticate(store, "demo-admin@order-desk.test", "demo1234")
    assert admin == UserRecord("demo-admin@order-desk.test", "org-demo", "admin")


# --- sign-in and sign-up ---

service = auth(SERVICE, sub="web")


def _client_with(*users: tuple[str, str, str]) -> TestClient:
    client = make_client()
    for email, org_id, role in users:
        register(client.app.state.users, email, "password-1", org_id, role)
    return client


def test_login_returns_the_user() -> None:
    client = _client_with(("ann@a.test", "org-a", "admin"))
    resp = client.post(
        "/auth/login", headers=service, json={"email": "ANN@a.test", "password": "password-1"}
    )
    assert resp.status_code == 200
    assert resp.json() == {"email": "ann@a.test", "org_id": "org-a", "role": "admin"}


@pytest.mark.parametrize("email", ["ann@a.test", "nobody@a.test"])
def test_login_failure_does_not_say_which_part_was_wrong(email: str) -> None:
    client = _client_with(("ann@a.test", "org-a", "admin"))
    resp = client.post(
        "/auth/login", headers=service, json={"email": email, "password": "wrong-password"}
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "invalid credentials"


@pytest.mark.parametrize("path", ["/auth/login", "/auth/signup"])
def test_sign_in_endpoints_need_the_service_scope(path: str) -> None:
    """Only the web server may ask the API to check a password."""
    client = _client_with(("ann@a.test", "org-a", "admin"))
    resp = client.post(
        path, headers=auth(ADMIN), json={"email": "ann@a.test", "password": "password-1"}
    )
    assert resp.status_code == 403


def test_signup_founds_an_org_and_makes_its_admin() -> None:
    client = make_client()
    resp = client.post(
        "/auth/signup", headers=service, json={"email": "New@Corp.test", "password": "password-1"}
    )
    assert resp.status_code == 201
    user = resp.json()
    assert user["email"] == "new@corp.test"
    assert user["role"] == "admin"
    assert user["org_id"].startswith("org-")
    assert user["org_id"] != "org-demo"
    login = client.post(
        "/auth/login", headers=service, json={"email": "new@corp.test", "password": "password-1"}
    )
    assert login.status_code == 200


def test_signup_refuses_a_taken_email() -> None:
    client = _client_with(("ann@a.test", "org-a", "admin"))
    resp = client.post(
        "/auth/signup", headers=service, json={"email": "ann@a.test", "password": "password-1"}
    )
    assert resp.status_code == 409


@pytest.mark.parametrize("password", ["short", "x" * 73])
def test_password_must_be_8_to_72_bytes(password: str) -> None:
    client = make_client()
    resp = client.post(
        "/auth/signup", headers=service, json={"email": "new@corp.test", "password": password}
    )
    assert resp.status_code == 422


def test_signup_needs_a_plausible_email() -> None:
    client = make_client()
    resp = client.post(
        "/auth/signup", headers=service, json={"email": "not-an-email", "password": "password-1"}
    )
    assert resp.status_code == 422


# --- members ---


def test_members_list_shows_only_the_callers_org() -> None:
    client = _client_with(
        ("ann@a.test", "org-a", "admin"),
        ("zed@a.test", "org-a", "reviewer"),
        ("bob@b.test", "org-b", "admin"),
    )
    resp = client.get("/org/members", headers=auth(ADMIN, org_id="org-a"))
    assert [m["email"] for m in resp.json()] == ["ann@a.test", "zed@a.test"]


def test_members_are_admin_only() -> None:
    client = make_client()
    assert client.get("/org/members", headers=auth(REVIEWER)).status_code == 403
    add = client.post(
        "/org/members",
        headers=auth(REVIEWER),
        json={"email": "x@a.test", "password": "password-1"},
    )
    assert add.status_code == 403


def test_added_member_is_a_reviewer_in_the_admins_org() -> None:
    """The org comes from the token and the role is fixed: neither is the
    caller's to choose."""
    client = make_client()
    resp = client.post(
        "/org/members",
        headers=auth(ADMIN, org_id="org-a"),
        json={"email": "New@a.test", "password": "password-1"},
    )
    assert resp.status_code == 201
    assert resp.json() == {"email": "new@a.test", "org_id": "org-a", "role": "reviewer"}


def test_add_member_refuses_a_taken_email() -> None:
    client = _client_with(("ann@a.test", "org-b", "reviewer"))
    resp = client.post(
        "/org/members",
        headers=auth(ADMIN, org_id="org-a"),
        json={"email": "ann@a.test", "password": "password-1"},
    )
    assert resp.status_code == 409


def test_remove_member() -> None:
    client = _client_with(("zed@a.test", "org-a", "reviewer"))
    resp = client.delete("/org/members/zed@a.test", headers=auth(ADMIN, org_id="org-a"))
    assert resp.status_code == 200
    assert client.app.state.users.get("zed@a.test") is None


def test_remove_refuses_self_admins_and_other_orgs() -> None:
    client = _client_with(
        ("boss@a.test", "org-a", "admin"),
        ("other-admin@a.test", "org-a", "admin"),
        ("bob@b.test", "org-b", "reviewer"),
    )
    me = auth(ADMIN, org_id="org-a", sub="boss@a.test")
    assert client.delete("/org/members/boss@a.test", headers=me).status_code == 400
    assert client.delete("/org/members/other-admin@a.test", headers=me).status_code == 400
    # another tenant's user is indistinguishable from a missing one
    assert client.delete("/org/members/bob@b.test", headers=me).status_code == 404
    assert client.delete("/org/members/nobody@a.test", headers=me).status_code == 404
    assert client.app.state.users.get("bob@b.test") is not None


def test_identity_actions_are_audited() -> None:
    client = _client_with(("boss@a.test", "org-a", "admin"))
    me = auth(ADMIN, org_id="org-a", sub="boss@a.test")
    client.post("/org/members", headers=me, json={"email": "z@a.test", "password": "password-1"})
    client.delete("/org/members/z@a.test", headers=me)
    client.post(
        "/auth/login", headers=service, json={"email": "boss@a.test", "password": "password-1"}
    )
    events = client.get("/org/audit", headers=me).json()
    assert [(e["action"], e["actor"], e["target"]) for e in reversed(events)] == [
        ("member.added", "boss@a.test", "z@a.test"),
        ("member.removed", "boss@a.test", "z@a.test"),
        ("auth.login", "boss@a.test", None),
    ]
    assert "password" not in str(events)


# --- demo accounts ---


def _settings(**overrides) -> Settings:
    values = {
        "adapter_model": "x",
        "vllm_base_url": "",
        "vllm_api_key": "EMPTY",
        "jwt_secret": SECRET,
    }
    return Settings(**{**values, **overrides})


def test_no_database_app_has_the_demo_accounts() -> None:
    client = TestClient(create_app(_settings()))
    resp = client.post(
        "/auth/login",
        headers=service,
        json={"email": "demo-admin@order-desk.test", "password": "demo1234"},
    )
    assert resp.status_code == 200
    assert resp.json()["org_id"] == "org-demo"


def test_database_app_is_never_seeded_with_demo_accounts(tmp_path) -> None:
    """A well-known password must not appear in a real database on its own."""
    client = TestClient(create_app(_settings(database_url=f"sqlite:///{tmp_path / 'a.db'}")))
    resp = client.post(
        "/auth/login",
        headers=service,
        json={"email": "demo-admin@order-desk.test", "password": "demo1234"},
    )
    assert resp.status_code == 401


def test_the_service_token_cannot_read_or_change_the_queue() -> None:
    """It exists to check a password and register an account, nothing else."""
    from builders import order_item

    client = make_client([order_item("EXC-AB12CD")])
    service = auth(SERVICE, org_id=None, sub="web")

    assert client.get("/exceptions", headers=service).status_code == 403
    assert client.delete("/exceptions/EXC-AB12CD", headers=service).status_code == 403
    assert client.get("/jobs", headers=service).status_code == 403


def _web_token(email: str, org_id: str, scopes=REVIEWER) -> dict[str, str]:
    """A token as the web server mints it for a signed-in person."""
    import time

    import jwt

    now = int(time.time())
    payload = {
        "sub": email,
        "org_id": org_id,
        "scopes": scopes,
        "via": "web",
        "iat": now,
        "exp": now + 300,
    }
    return {"Authorization": f"Bearer {jwt.encode(payload, SECRET, algorithm='HS256')}"}


def test_a_removed_member_loses_access_at_once() -> None:
    """Their browser session lives on for weeks; the API must not."""
    client = make_client()
    register(client.app.state.users, "rev@a.test", "password-1", "org-a", "reviewer")
    token = _web_token("rev@a.test", "org-a")
    assert client.get("/exceptions", headers=token).status_code == 200

    client.delete("/org/members/rev@a.test", headers=auth(ADMIN, sub="boss@a.test"))

    assert client.get("/exceptions", headers=token).status_code == 401


def test_a_web_token_must_match_the_account_it_names() -> None:
    client = make_client()
    register(client.app.state.users, "rev@a.test", "password-1", "org-a", "reviewer")

    assert client.get("/exceptions", headers=_web_token("rev@a.test", "org-b")).status_code == 401
    assert (
        client.get("/org/audit", headers=_web_token("rev@a.test", "org-a", ADMIN)).status_code
        == 401
    )
    assert client.get("/exceptions", headers=_web_token("ghost@a.test", "org-a")).status_code == 401


def test_signup_can_be_closed_once_the_customer_has_their_org() -> None:
    """On a customer's host a stranger must not found an org and spend the model key."""
    client = make_client()
    client.app.state.settings = replace(client.app.state.settings, signup_open=False)

    resp = client.post(
        "/auth/signup", headers=service, json={"email": "new@corp.test", "password": "password-1"}
    )

    assert (resp.status_code, resp.json()["detail"]) == (403, "sign-up is closed on this server")


# --- guessing a password is slowed to a crawl ---


def _try(client, email: str, password: str):
    return client.post("/auth/login", headers=service, json={"email": email, "password": password})


@pytest.mark.parametrize("email", ["ann@a.test", "nobody@a.test"])
def test_five_wrong_passwords_close_the_door_for_a_while(email: str) -> None:
    """The same for an address with no account: the refusal must not say
    which addresses have one."""
    client = _client_with(("ann@a.test", "org-a", "admin"))
    for _ in range(5):
        assert _try(client, email, "wrong-password").status_code == 401

    locked = _try(client, email.upper(), "password-1")  # even the right password now

    assert locked.status_code == 429
    assert "try again" in locked.json()["detail"]
    assert _try(client, "ben@a.test", "wrong-password").status_code == 401  # others unaffected


def test_the_door_opens_again_after_the_wait(monkeypatch) -> None:
    client = _client_with(("ann@a.test", "org-a", "admin"))
    guard = client.app.state.login_guard
    now = [1000.0]
    guard.clock = lambda: now[0]
    for _ in range(5):
        _try(client, "ann@a.test", "wrong-password")
    assert _try(client, "ann@a.test", "password-1").status_code == 429

    now[0] += 15 * 60 + 1

    assert _try(client, "ann@a.test", "password-1").status_code == 200


def test_a_right_password_forgets_the_earlier_slips() -> None:
    client = _client_with(("ann@a.test", "org-a", "admin"))
    for _ in range(4):
        _try(client, "ann@a.test", "wrong-password")
    assert _try(client, "ann@a.test", "password-1").status_code == 200

    for _ in range(4):
        _try(client, "ann@a.test", "wrong-password")
    assert _try(client, "ann@a.test", "password-1").status_code == 200


def test_a_lockout_is_on_the_audit_trail_once() -> None:
    client = _client_with(("ann@a.test", "org-a", "admin"))
    for _ in range(8):
        _try(client, "ann@a.test", "wrong-password")

    events = [e.action for e in client.app.state.audit.list("org-a")]
    assert events.count("auth.locked") == 1


def test_the_guard_does_not_remember_addresses_forever() -> None:
    from order_desk.api.login_guard import MAX_TRACKED, LoginGuard

    now = [0.0]
    guard = LoginGuard(clock=lambda: now[0])
    for n in range(MAX_TRACKED):
        guard.enter(f"stranger-{n}@x.test")
    now[0] += 16 * 60
    guard.enter("one-more@x.test")

    assert len(guard._failures) == 1


def test_an_absurdly_long_address_is_refused_without_being_remembered() -> None:
    client = _client_with(("ann@a.test", "org-a", "admin"))

    resp = _try(client, "a" * 5000 + "@x.test", "whatever-1")

    assert resp.status_code == 401
    assert client.app.state.login_guard._failures == {}


def test_guesses_made_at_the_same_moment_are_all_counted() -> None:
    """Each attempt is counted before its password is checked, so a burst
    sent together cannot all slip past the limit."""
    from order_desk.api.login_guard import MAX_FAILURES, LoginGuard

    guard = LoginGuard(clock=lambda: 0.0)

    let_in = [guard.enter("ann@a.test") == 0 for _ in range(40)]

    assert sum(let_in) == MAX_FAILURES


def test_a_full_guard_makes_room_by_dropping_the_address_with_the_fewest_misses() -> None:
    """Neither waved through uncounted nor refused: a new address is always
    counted, and the one closest to locked out is the last to be forgotten."""
    from order_desk.api.login_guard import MAX_FAILURES, MAX_TRACKED, LoginGuard

    guard = LoginGuard(clock=lambda: 0.0)
    for _ in range(MAX_FAILURES):
        guard.enter("victim@x.test")
    for n in range(MAX_TRACKED - 1):
        guard.enter(f"stranger-{n}@x.test")

    assert guard.enter("newcomer@x.test") == 0  # let in, and counted
    assert len(guard._failures) == MAX_TRACKED
    assert "newcomer@x.test" in guard._failures
    assert guard.enter("victim@x.test") > 0  # still locked: junk did not push it out


# --- one source guessing at many addresses ---


def test_one_source_guessing_across_addresses_is_stopped_too() -> None:
    """Per-address counting alone lets one machine try a few passwords on
    every account. The web server says where each attempt came from."""
    client = _client_with(("ann@a.test", "org-a", "admin"))

    def attempt(email: str, source: str, password: str = "wrong-password"):
        body = {"email": email, "password": password, "client": source}
        return client.post("/auth/login", headers=service, json=body)

    for n in range(20):
        assert attempt(f"user-{n}@a.test", "203.0.113.9").status_code == 401

    assert attempt("ann@a.test", "203.0.113.9", "password-1").status_code == 429
    assert attempt("ann@a.test", "198.51.100.7", "password-1").status_code == 200


def test_signing_in_does_not_wipe_a_sources_count() -> None:
    """Otherwise one real account would let its owner guess at all the others."""
    client = _client_with(("ann@a.test", "org-a", "admin"))

    def attempt(email: str, password: str):
        body = {"email": email, "password": password, "client": "203.0.113.9"}
        return client.post("/auth/login", headers=service, json=body).status_code

    for n in range(20):
        attempt(f"user-{n}@a.test", "wrong-password")
        if n < 19:  # a right password from the same office is never the one refused
            assert attempt("ann@a.test", "password-1") == 200

    assert attempt("someone-else@a.test", "wrong-password") == 429

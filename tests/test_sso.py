"""SSO: who an identity is, and which org a first sign-in lands in."""

import pytest
from builders import ADMIN, REVIEWER, SERVICE, auth, make_client
from db_backends import fresh_engine, sql_urls

from order_desk.api.org_settings import DomainTaken, InMemoryOrgSettings, SsoClaim
from order_desk.api.users import InMemoryUserStore, UserRecord
from order_desk.db.crypto import SecretBox
from order_desk.db.org_settings import SqlOrgSettings
from order_desk.db.users import SqlUserStore

ISSUER = "https://idp.example.com"
SERVICE_AUTH = auth(SERVICE, org_id=None, sub="web")


def _users():
    yield pytest.param(InMemoryUserStore, id="memory")
    for url in sql_urls():
        yield pytest.param(lambda url=url: SqlUserStore(fresh_engine(url)), id=url.split(":")[0])


def _settings():
    yield pytest.param(InMemoryOrgSettings, id="memory")
    for url in sql_urls():
        yield pytest.param(
            lambda url=url: SqlOrgSettings(fresh_engine(url), SecretBox("k")),
            id=url.split(":")[0],
        )


@pytest.mark.parametrize("make", _users())
def test_an_sso_account_is_found_by_issuer_and_subject(make) -> None:
    store = make()
    ann = UserRecord("ann@acme.test", "org-a", "reviewer")
    store.add(ann, None, sso=(ISSUER, "sub-1"))

    assert store.find_sso(ISSUER, "sub-1") == ann
    assert store.find_sso(ISSUER, "sub-2") is None
    assert store.find_sso("https://other.example.com", "sub-1") is None


@pytest.mark.parametrize("make", _users())
def test_a_password_account_can_be_linked_to_an_identity(make) -> None:
    store = make()
    ann = UserRecord("ann@acme.test", "org-a", "admin")
    store.add(ann, "hash")

    store.link_sso("ann@acme.test", ISSUER, "sub-1")

    assert store.find_sso(ISSUER, "sub-1") == ann
    assert store.password_hash("ann@acme.test") == "hash"


@pytest.mark.parametrize("make", _settings())
def test_a_claim_counts_only_once_it_is_verified(make) -> None:
    settings = make()
    settings.set_sso_claim("org-a", "acme.test", "tok-a")

    assert settings.get_sso_claim("org-a") == SsoClaim("acme.test", "tok-a", False)
    assert settings.org_for_sso_domain("acme.test") is None

    settings.verify_sso_claim("org-a")

    assert settings.get_sso_claim("org-a").verified is True
    assert settings.org_for_sso_domain("acme.test") == "org-a"
    assert settings.org_for_sso_domain("other.test") is None


@pytest.mark.parametrize("make", _settings())
def test_two_orgs_may_ask_but_only_one_can_hold_a_domain(make) -> None:
    """A pending claim blocks nobody, so a domain cannot be squatted."""
    settings = make()
    settings.set_sso_claim("org-a", "acme.test", "tok-a")
    settings.set_sso_claim("org-b", "acme.test", "tok-b")
    settings.verify_sso_claim("org-b")

    with pytest.raises(DomainTaken):
        settings.verify_sso_claim("org-a")
    assert settings.org_for_sso_domain("acme.test") == "org-b"


@pytest.mark.parametrize("make", _settings())
def test_a_released_domain_can_be_claimed_again(make) -> None:
    settings = make()
    settings.set_sso_claim("org-a", "acme.test", "tok-a")
    settings.verify_sso_claim("org-a")
    settings.set_sso_claim("org-a", "", "")

    assert settings.get_sso_claim("org-a") == SsoClaim("", "", False)
    assert settings.org_for_sso_domain("") is None
    settings.set_sso_claim("org-b", "acme.test", "tok-b")
    settings.verify_sso_claim("org-b")
    assert settings.org_for_sso_domain("acme.test") == "org-b"


@pytest.mark.parametrize("make", _settings())
def test_changing_the_domain_starts_unverified_again(make) -> None:
    settings = make()
    settings.set_sso_claim("org-a", "acme.test", "tok-a")
    settings.verify_sso_claim("org-a")
    settings.set_sso_claim("org-a", "other.test", "tok-2")

    assert settings.get_sso_claim("org-a").verified is False
    assert settings.org_for_sso_domain("acme.test") is None


# --- the API ---


def _ask(client, domain="acme.test", org_id="org-a"):
    """Claim a domain: pending until its DNS record is checked."""
    return client.put(
        "/org/sso-domain", headers=auth(ADMIN, org_id=org_id), json={"domain": domain}
    )


def _verify(client, org_id="org-a", published=True):
    """Check the claim against a DNS that does (or does not) hold the record."""
    claim = client.get("/org/sso-domain", headers=auth(ADMIN, org_id=org_id)).json()
    records = {claim["txt_name"]: [claim["txt_value"]]} if published else {}
    client.app.state.txt_lookup = lambda name: records.get(name, [])
    return client.post("/org/sso-domain/verify", headers=auth(ADMIN, org_id=org_id))


def _claim(client, domain="acme.test", org_id="org-a"):
    """Claim and prove a domain, as an admin who controls its DNS would."""
    resp = _ask(client, domain, org_id)
    if domain and resp.status_code == 200:
        _verify(client, org_id)
    return resp


def _sso(client, email="ann@acme.test", subject="sub-1", verified=True, headers=SERVICE_AUTH):
    body = {"issuer": ISSUER, "subject": subject, "email": email, "email_verified": verified}
    return client.post("/auth/sso", headers=headers, json=body)


def test_first_sign_in_provisions_a_reviewer_in_the_claiming_org() -> None:
    client = make_client()
    _claim(client)

    resp = _sso(client, email="Ann@Acme.test")

    assert resp.status_code == 200
    assert resp.json() == {"email": "ann@acme.test", "org_id": "org-a", "role": "reviewer"}
    assert client.app.state.users.password_hash("ann@acme.test") is None


def test_a_returning_user_is_found_by_identity_not_by_email_or_domain() -> None:
    client = make_client()
    _claim(client)
    _sso(client)
    _claim(client, domain="")  # the org released its domain

    again = _sso(client, email="ann.renamed@elsewhere.test")

    assert again.json() == {"email": "ann@acme.test", "org_id": "org-a", "role": "reviewer"}


def test_an_unverified_email_gets_no_account() -> None:
    client = make_client()
    _claim(client)

    resp = _sso(client, verified=False)

    assert resp.status_code == 403
    assert client.app.state.users.get("ann@acme.test") is None


def test_an_unclaimed_domain_gets_no_account() -> None:
    client = make_client()

    resp = _sso(client)

    assert resp.status_code == 403
    assert "acme.test" in resp.json()["detail"]


def test_an_existing_account_in_the_same_org_is_linked_and_keeps_its_role() -> None:
    client = make_client()
    _claim(client)
    client.app.state.users.add(UserRecord("ann@acme.test", "org-a", "admin"), "hash")

    assert _sso(client).json()["role"] == "admin"
    assert client.app.state.users.find_sso(ISSUER, "sub-1").email == "ann@acme.test"


def test_an_unverified_email_cannot_take_over_an_existing_account() -> None:
    client = make_client()
    _claim(client)
    client.app.state.users.add(UserRecord("ann@acme.test", "org-a", "admin"), "hash")

    assert _sso(client, verified=False).status_code == 403
    assert client.app.state.users.find_sso(ISSUER, "sub-1") is None


def test_an_account_in_another_org_is_never_moved() -> None:
    client = make_client()
    _claim(client)
    client.app.state.users.add(UserRecord("ann@acme.test", "org-b", "admin"), "hash")

    assert _sso(client).status_code == 403
    assert client.app.state.users.get("ann@acme.test").org_id == "org-b"


def test_only_the_service_token_may_ask() -> None:
    client = make_client()
    _claim(client)

    assert _sso(client, headers=auth(ADMIN)).status_code == 403
    assert _sso(client, headers={}).status_code == 401


def test_sso_sign_ins_are_audited() -> None:
    client = make_client()
    _claim(client)
    _sso(client)
    _sso(client)

    actions = [e["action"] for e in client.get("/org/audit", headers=auth(ADMIN)).json()]

    assert actions[:3] == ["auth.sso.login", "auth.sso.login", "auth.sso.provisioned"]


def test_claiming_normalises_the_domain_and_says_what_to_publish() -> None:
    client = make_client()

    body = _ask(client, domain=" @Acme.Test ").json()

    assert (body["domain"], body["verified"]) == ("acme.test", False)
    assert body["txt_name"] == "_order-desk-verify.acme.test"
    assert len(body["txt_value"]) >= 32
    seen = client.get("/org/sso-domain", headers=auth(REVIEWER)).json()
    assert (seen["domain"], seen["verified"], seen["txt_value"]) == ("acme.test", False, None)


def test_an_unproven_claim_lets_nobody_in() -> None:
    """Anyone can type a domain; only its DNS proves it is theirs."""
    client = make_client()
    _ask(client)

    assert _sso(client).status_code == 403
    assert client.app.state.users.get("ann@acme.test") is None


def test_verification_needs_the_published_record() -> None:
    client = make_client()
    _ask(client)

    assert _verify(client, published=False).status_code == 409
    assert _verify(client, published=True).json()["verified"] is True
    assert _sso(client).status_code == 200


def test_the_first_org_to_prove_a_domain_holds_it() -> None:
    client = make_client()
    _ask(client, org_id="org-a")
    _ask(client, org_id="org-b")
    _verify(client, org_id="org-b")

    assert _verify(client, org_id="org-a").status_code == 409
    assert _sso(client).json()["org_id"] == "org-b"


def test_verifying_without_a_claim_is_refused() -> None:
    assert _verify(make_client()).status_code == 400


@pytest.mark.parametrize(
    "domain", ["gmail.com", "QQ.com", "googlemail.com", "not a domain", "acme", "a@b.test"]
)
def test_public_or_malformed_domains_are_refused(domain) -> None:
    assert _ask(make_client(), domain=domain).status_code == 400


def test_a_reviewer_cannot_claim_a_domain() -> None:
    client = make_client()
    resp = client.put("/org/sso-domain", headers=auth(REVIEWER), json={"domain": "acme.test"})
    assert resp.status_code == 403


def test_claiming_is_audited() -> None:
    client = make_client()
    _claim(client)
    _claim(client, domain="")

    events = client.get("/org/audit", headers=auth(ADMIN)).json()

    assert [e["action"] for e in events] == [
        "settings.sso_domain.cleared",
        "settings.sso_domain.verified",
        "settings.sso_domain.set",
    ]
    assert events[2]["detail"] == {"domain": "acme.test"}


def test_a_claim_changed_during_the_dns_check_is_not_verified() -> None:
    """The check proves one domain. If the claim is swapped for another while
    DNS is being asked, the other must not come out verified."""
    client = make_client()
    _ask(client, domain="acme.test")
    claim = client.get("/org/sso-domain", headers=auth(ADMIN)).json()

    def lookup_while_the_claim_changes(name):
        _ask(client, domain="victim.test")  # a second request, mid-check
        return [claim["txt_value"]]

    client.app.state.txt_lookup = lookup_while_the_claim_changes
    resp = client.post("/org/sso-domain/verify", headers=auth(ADMIN))

    assert resp.status_code == 409
    after = client.get("/org/sso-domain", headers=auth(ADMIN)).json()
    assert (after["domain"], after["verified"]) == ("victim.test", False)
    assert client.app.state.org_settings.org_for_sso_domain("victim.test") is None

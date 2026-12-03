"""Connecting an org to its own system, and what the API does once it is."""

import pytest
from builders import ADMIN, REVIEWER, auth
from test_erp_push import FakeErp
from test_export import _approve, client  # noqa: F401  (the app on a database)

from order_desk.erp.base import ErpRejected

CONNECTION = {"kind": "unleashed", "account": "api-id-1", "key": "api-key-topsecret"}


@pytest.fixture
def erp(client):  # noqa: F811
    fake = FakeErp()
    client.app.state.erp_connector = lambda connection: fake if connection["kind"] else None
    return fake


def connect(client) -> None:  # noqa: F811
    assert client.put("/org/erp", headers=auth(ADMIN), json=CONNECTION).status_code == 200


def run_jobs(client) -> None:  # noqa: F811
    while client.app.state.worker.run_once():
        pass


def test_only_an_admin_connects_the_erp(client) -> None:  # noqa: F811
    assert client.put("/org/erp", headers=auth(REVIEWER), json=CONNECTION).status_code == 403
    assert client.post("/org/erp/sync", headers=auth(REVIEWER)).status_code == 403


def test_the_connection_is_kept_and_the_key_is_never_shown_again(client) -> None:  # noqa: F811
    saved = client.put("/org/erp", headers=auth(ADMIN), json=CONNECTION)
    read = client.get("/org/erp", headers=auth(ADMIN))

    wanted = {"configured": True, "kind": "unleashed", "name": "Unleashed", "account": "api-id-1"}
    assert saved.json() == read.json() == wanted
    assert "topsecret" not in saved.text + read.text
    event = client.app.state.audit.list("org-a")[0]
    assert (event.action, event.detail) == (
        "settings.erp.set",
        {"kind": "unleashed", "account": "api-id-1"},
    )
    other = client.get("/org/erp", headers=auth(ADMIN, org_id="org-b")).json()
    assert other["configured"] is False


def test_a_system_there_is_no_connector_for_is_refused(client) -> None:  # noqa: F811
    resp = client.put("/org/erp", headers=auth(ADMIN), json={**CONNECTION, "kind": "sap"})

    assert resp.status_code == 400


def test_a_connection_needs_all_of_its_parts_or_none(client) -> None:  # noqa: F811
    half = client.put("/org/erp", headers=auth(ADMIN), json={**CONNECTION, "key": ""})
    connect(client)
    cleared = client.put(
        "/org/erp", headers=auth(ADMIN), json={"kind": "", "account": "", "key": ""}
    )

    assert half.status_code == 400
    assert cleared.json()["configured"] is False


def test_testing_the_connection_says_what_the_system_said(client, erp) -> None:  # noqa: F811
    assert client.post("/org/erp/test", headers=auth(ADMIN)).status_code == 409  # none yet
    connect(client)

    fine = client.post("/org/erp/test", headers=auth(ADMIN)).json()
    erp.check = lambda: (_ for _ in ()).throw(ErpRejected("the API id or key was refused"))
    refused = client.post("/org/erp/test", headers=auth(ADMIN)).json()

    assert fine == {"ok": True, "detail": "Acme test account"}
    assert refused == {"ok": False, "detail": "the API id or key was refused"}


def test_a_sync_is_queued_and_fills_the_master(client, erp) -> None:  # noqa: F811
    connect(client)

    queued = client.post("/org/erp/sync", headers=auth(ADMIN))
    run_jobs(client)

    assert (queued.status_code, queued.json()["kind"]) == (202, "sync_master")
    assert client.app.state.master.get_product("org-a", "BRK-20").name == "20A breaker"


def test_an_approved_order_goes_to_the_erp_on_its_own(client, erp) -> None:  # noqa: F811
    connect(client)

    approved = _approve(client, "EXC-1")
    run_jobs(client)

    order_id = approved.json()["fulfillment"]["order_id"]
    assert erp.created == [order_id]
    state = client.get("/export", headers=auth(ADMIN)).json()
    assert state["waiting"] == []
    assert [(o["order_id"], o["erp_ref"]) for o in state["sent"]] == [(order_id, "SO-00001")]
    assert state["erp"] == "Unleashed"


def test_without_a_connection_an_approved_order_just_waits_for_export(client, erp) -> None:  # noqa: F811
    _approve(client, "EXC-1")
    run_jobs(client)

    state = client.get("/export", headers=auth(ADMIN)).json()
    assert (erp.created, len(state["waiting"]), state["sent"], state["erp"]) == ([], 1, [], None)


def test_a_refused_order_shows_why_and_can_be_sent_again(client, erp) -> None:  # noqa: F811
    connect(client)
    erp.fail = ErpRejected("customer CUST-0001 is not in Unleashed")
    order_id = _approve(client, "EXC-1").json()["fulfillment"]["order_id"]
    run_jobs(client)

    (waiting,) = client.get("/export", headers=auth(ADMIN)).json()["waiting"]
    assert waiting["erp_error"] == "customer CUST-0001 is not in Unleashed"

    erp.fail = None
    again = client.post(f"/export/orders/{order_id}/send", headers=auth(ADMIN))
    run_jobs(client)

    assert again.status_code == 202
    assert client.get("/export", headers=auth(ADMIN)).json()["sent"][0]["erp_ref"] == "SO-00001"
    assert client.post(f"/export/orders/{order_id}/send", headers=auth(ADMIN)).status_code == 409
    other_org = auth(ADMIN, org_id="org-b")
    assert client.post(f"/export/orders/{order_id}/send", headers=other_org).status_code == 404

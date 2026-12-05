"""Extraction over HTTP: the request queues a job, a worker does the work."""

import imaplib
import time
from datetime import UTC, datetime, timedelta

import pytest
from builders import SECRET, FakeExtractor, FakeImap, auth
from fastapi.testclient import TestClient
from store_backend import install_stores

from order_desk.api.app import create_app
from order_desk.api.config import Settings
from order_desk.jobs.queue import MAX_ATTEMPTS


def _app(extractor=None, **settings) -> TestClient:
    values = {"adapter_model": "x", "vllm_base_url": "", "vllm_api_key": "", "jwt_secret": SECRET}
    app = create_app(Settings(**{**values, **settings}))
    install_stores(app, [])
    app.state.live_extractor = extractor
    return TestClient(app)


SERVER_MAILBOX = {
    "imap_host": "imap.example.com",
    "imap_username": "orders@example.com",
    "imap_password": "pw",
}


@pytest.fixture(autouse=True)
def fake_imap(monkeypatch):
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeImap)
    FakeImap.seen.clear()


def drain(client: TestClient) -> None:
    while client.app.state.worker.run_once():
        pass


def _extract(client, org_id="org-a", sub="ann@a.test"):
    return client.post(
        "/exceptions/extract",
        headers=auth(org_id=org_id, sub=sub),
        json={"subject": "new order", "body": "20 rolls of tape"},
    )


def _jobs(client, org_id="org-a"):
    return client.get("/jobs", headers=auth(org_id=org_id)).json()


def _ids(client, org_id="org-a"):
    return [it["id"] for it in client.get("/exceptions", headers=auth(org_id=org_id)).json()]


def test_extract_returns_202_and_a_queued_job() -> None:
    client = _app(FakeExtractor())

    resp = _extract(client)

    assert resp.status_code == 202
    job = resp.json()
    assert (job["kind"], job["status"], job["attempts"]) == ("extract_email", "queued", 0)
    assert _ids(client) == []  # nothing has run yet


def test_the_worker_lands_the_item_in_the_callers_queue() -> None:
    client = _app(FakeExtractor())
    _extract(client)

    drain(client)

    job = _jobs(client)[0]
    assert job["status"] == "succeeded"
    assert _ids(client) == [job["result"]["item_id"]]


def test_deleting_a_pasted_item_takes_its_text_out_of_the_job() -> None:
    client = _app(FakeExtractor())
    job_id = _extract(client).json()["id"]
    drain(client)
    (item_id,) = _ids(client)

    client.delete(f"/exceptions/{item_id}", headers=auth(org_id="org-a"))

    assert client.app.state.jobs.get_job("org-a", job_id).payload == {"actor": "ann@a.test"}


def test_extract_is_scoped_to_the_callers_org() -> None:
    client = _app(FakeExtractor())
    _extract(client, org_id="org-a")
    drain(client)

    assert len(_ids(client, "org-a")) == 1
    assert _ids(client, "org-b") == []


def test_extract_inbox_queues_a_pull_and_the_worker_extracts_each_email() -> None:
    client = _app(FakeExtractor(), **SERVER_MAILBOX)

    resp = client.post("/exceptions/extract-inbox", headers=auth(org_id="org-demo"), json={})

    assert resp.status_code == 202
    assert [j["kind"] for j in resp.json()] == ["pull_mailbox"]
    drain(client)
    assert len(_ids(client, "org-demo")) == 2
    pull = next(j for j in _jobs(client, "org-demo") if j["kind"] == "pull_mailbox")
    assert pull["result"] == {"fetched": 2, "queued": 2, "duplicates": 0}


def test_pulling_the_same_mailbox_twice_extracts_each_email_once() -> None:
    client = _app(FakeExtractor(), **SERVER_MAILBOX)
    for _ in range(2):
        client.post("/exceptions/extract-inbox", headers=auth(org_id="org-demo"), json={})
        drain(client)

    assert len(_ids(client, "org-demo")) == 2


def test_the_orgs_own_mailbox_is_preferred() -> None:
    client = _app(FakeExtractor(), **SERVER_MAILBOX)
    client.app.state.org_settings.set_mailbox("org-a", "imap.a.test", "orders@a.test", "org-pw")

    client.post("/exceptions/extract-inbox", headers=auth(), json={})
    drain(client)

    assert ("login", "orders@a.test", "org-pw") in FakeImap.seen


def test_reviewer_credentials_are_used_in_the_request_and_never_queued() -> None:
    client = _app(FakeExtractor(), **SERVER_MAILBOX)

    resp = client.post(
        "/exceptions/extract-inbox",
        headers=auth(),
        json={
            "address": "reviewer@own-mail.com",
            "host": "imap.own-mail.com",
            "password": "own-app-password",
        },
    )

    assert resp.status_code == 202
    assert [j["kind"] for j in resp.json()] == ["extract_email", "extract_email"]
    assert ("login", "reviewer@own-mail.com", "own-app-password") in FakeImap.seen
    queue = client.app.state.jobs
    assert "own-app-password" not in str([j.payload for j in queue.list_recent("org-a")])
    drain(client)
    assert len(_ids(client)) == 2


def test_jobs_are_listed_for_the_callers_org_only() -> None:
    client = _app(FakeExtractor())
    _extract(client, org_id="org-a")

    assert len(_jobs(client, "org-a")) == 1
    assert _jobs(client, "org-b") == []


class _BrokenExtractor:
    def extract(self, subject, body, item_id):
        raise RuntimeError("adapter is down")


def test_a_failed_job_reports_its_error() -> None:
    client = _app(_BrokenExtractor())
    queue = client.app.state.jobs
    now = datetime(2026, 12, 1, tzinfo=UTC)
    queue.clock = lambda: now
    _extract(client)

    for _ in range(MAX_ATTEMPTS):
        drain(client)
        now += timedelta(minutes=10)

    job = _jobs(client)[0]
    assert (job["status"], job["attempts"]) == ("failed", MAX_ATTEMPTS)
    assert job["error"] == "RuntimeError: adapter is down"
    assert _jobs(client, "org-b") == []


def test_job_payload_is_not_exposed() -> None:
    client = _app(FakeExtractor())

    assert "payload" not in _extract(client).json()
    assert "payload" not in _jobs(client)[0]


def test_extract_is_503_when_live_extraction_is_not_configured() -> None:
    client = _app(None)

    assert _extract(client).status_code == 503
    assert _jobs(client) == []


def test_extract_inbox_password_without_host_is_rejected() -> None:
    client = _app(FakeExtractor(), **SERVER_MAILBOX)
    resp = client.post(
        "/exceptions/extract-inbox",
        headers=auth(),
        json={"address": "reviewer@own-mail.com", "password": "pw"},
    )
    assert resp.status_code == 400


def test_extract_inbox_rejects_unknown_address() -> None:
    client = _app(FakeExtractor(), **SERVER_MAILBOX)
    resp = client.post(
        "/exceptions/extract-inbox",
        headers=auth(org_id="org-demo"),
        json={"address": "other@example.com"},
    )
    assert resp.status_code == 400


def test_extract_inbox_503_without_a_mailbox() -> None:
    client = _app(FakeExtractor())
    resp = client.post("/exceptions/extract-inbox", headers=auth(), json={})
    assert resp.status_code == 503


def test_jobs_need_a_token() -> None:
    assert _app(FakeExtractor()).get("/jobs").status_code == 401


def _wait_for_status(client, status: str) -> str:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        jobs = _jobs(client)
        if jobs and jobs[0]["status"] == status:
            break
        time.sleep(0.02)
    return _jobs(client)[0]["status"]


def test_the_embedded_worker_runs_jobs() -> None:
    with _app(FakeExtractor()) as client:
        _extract(client)

        assert _wait_for_status(client, "succeeded") == "succeeded"


def test_no_worker_thread_when_disabled() -> None:
    with _app(FakeExtractor(), worker_embedded=False) as client:
        _extract(client)
        time.sleep(0.2)

        assert _jobs(client)[0]["status"] == "queued"


def test_the_servers_mailbox_is_the_demo_orgs_only() -> None:
    """IMAP_* in the environment is the operator's own mailbox: another org
    must not be able to pull it into its queue."""
    client = _app(FakeExtractor(), **SERVER_MAILBOX)

    resp = client.post("/exceptions/extract-inbox", headers=auth(org_id="org-a"), json={})
    shown = client.get("/org/mailbox", headers=auth(org_id="org-a")).json()

    assert resp.status_code == 503
    assert shown["configured"] is False
    assert _jobs(client, "org-a") == []


def test_a_failed_read_can_be_tried_again_from_the_queue() -> None:
    """The month's limit is reached: the message waits as a placeholder. Once
    the limit is lifted, one request reads it properly."""
    client = _app(FakeExtractor(), monthly_read_limit=1)
    client.post("/exceptions/extract", headers=auth(), json={"subject": "one", "body": "b"})
    drain(client)
    job_id = client.post(
        "/exceptions/extract", headers=auth(), json={"subject": "two", "body": "b"}
    ).json()["id"]
    drain(client)

    failed = next(j for j in client.get("/jobs", headers=auth()).json() if j["id"] == job_id)
    placeholder = next(
        i for i in client.get("/exceptions", headers=auth()).json() if i["subject"] == "two"
    )
    assert failed["status"] == "failed" and "limit of 1" in failed["error"]
    assert placeholder["checks"][0]["code"] == "extraction_failed"
    assert placeholder["checks"][0]["params"]["job_id"] == job_id

    client.app.state.settings = Settings(
        adapter_model="x", vllm_base_url="", vllm_api_key="", jwt_secret=SECRET
    )
    again = client.post(f"/jobs/{job_id}/retry", headers=auth())
    drain(client)

    assert (again.status_code, again.json()["status"]) == (202, "queued")
    item = next(
        i for i in client.get("/exceptions", headers=auth()).json() if i["subject"] == "two"
    )
    assert item["checks"] == []
    assert client.app.state.audit.list("org-a")[0].action == "item.extracted"


def test_only_a_failed_job_of_ones_own_org_is_retried() -> None:
    client = _app(FakeExtractor())
    job_id = client.post(
        "/exceptions/extract", headers=auth(), json={"subject": "s", "body": "b"}
    ).json()["id"]

    assert client.post(f"/jobs/{job_id}/retry", headers=auth()).status_code == 409  # not failed
    assert client.post(f"/jobs/{job_id}/retry", headers=auth(org_id="org-b")).status_code == 404
    assert client.post("/jobs/nope/retry", headers=auth()).status_code == 404
    assert client.post(f"/jobs/{job_id}/retry").status_code == 401


def test_only_a_failed_read_is_retried_here() -> None:
    """Other kinds of job have their own, admin-only ways to be run again."""
    client = _app(FakeExtractor())
    queue = client.app.state.jobs
    job = queue.enqueue("org-a", "sync_master", {"actor": "admin@a.test"})
    queue.claim()
    queue.fail(job.id, "boom", final=True)

    assert client.post(f"/jobs/{job.id}/retry", headers=auth()).status_code == 409

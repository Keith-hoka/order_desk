"""POST /inbound/{token}: a mail provider hands an email to an org."""

import json

from builders import ADMIN, SECRET, FakeExtractor, auth
from fastapi.testclient import TestClient
from store_backend import install_stores

from order_desk.api.app import create_app
from order_desk.api.config import Settings
from order_desk.api.inbound_routes import MAX_INBOUND_BYTES

RAW = (
    "Subject: tape order\r\nFrom: buyer@customer.test\r\n"
    "Message-ID: <w1@customer.test>\r\n\r\nPlease send 20 rolls."
)
RFC822 = {"Content-Type": "message/rfc822"}
POSTMARK = {
    "From": "buyer@customer.test",
    "Subject": "postmark order",
    "MessageID": "883953f4-6105-42a2-a16a-77a8eac79483",
    "TextBody": "Please send 5 pallets.",
}


def _client() -> TestClient:
    app = create_app(
        Settings(adapter_model="x", vllm_base_url="", vllm_api_key="", jwt_secret=SECRET)
    )
    install_stores(app, [])
    app.state.live_extractor = FakeExtractor()
    return TestClient(app)


def _token(client, org_id="org-a") -> str:
    return client.post("/org/inbound-token", headers=auth(ADMIN, org_id=org_id)).json()["token"]


def _drain(client) -> None:
    while client.app.state.worker.run_once():
        pass


def _subjects(client, org_id="org-a") -> list[str]:
    items = client.get("/exceptions", headers=auth(org_id=org_id)).json()
    return [it["subject"] for it in items]


def test_raw_email_is_queued_and_extracted_into_the_tokens_org() -> None:
    client = _client()
    token = _token(client)

    resp = client.post(f"/inbound/{token}", content=RAW, headers=RFC822)

    assert resp.status_code == 200
    assert resp.json()["status"] == "queued"
    _drain(client)
    assert _subjects(client) == ["tape order"]


def test_no_bearer_token_is_needed() -> None:
    client = _client()
    token = _token(client)

    assert client.post(f"/inbound/{token}", content=RAW, headers=RFC822).status_code == 200


def test_the_same_email_twice_is_extracted_once() -> None:
    client = _client()
    token = _token(client)
    client.post(f"/inbound/{token}", content=RAW, headers=RFC822)

    again = client.post(f"/inbound/{token}", content=RAW, headers=RFC822)

    assert (again.status_code, again.json()) == (200, {"status": "duplicate"})
    _drain(client)
    assert _subjects(client) == ["tape order"]


def test_postmark_json_is_accepted() -> None:
    client = _client()
    token = _token(client)

    resp = client.post(f"/inbound/{token}", json=POSTMARK)

    assert resp.json()["status"] == "queued"
    _drain(client)
    assert _subjects(client) == ["postmark order"]


def test_a_postmark_retry_is_a_duplicate() -> None:
    client = _client()
    token = _token(client)
    client.post(f"/inbound/{token}", json=POSTMARK)

    assert client.post(f"/inbound/{token}", json=POSTMARK).json() == {"status": "duplicate"}


def test_unknown_token_is_403() -> None:
    client = _client()
    _token(client)

    assert client.post("/inbound/not-a-token", content=RAW, headers=RFC822).status_code == 403


def test_rotated_token_is_403() -> None:
    client = _client()
    old = _token(client)
    _token(client)

    assert client.post(f"/inbound/{old}", content=RAW, headers=RFC822).status_code == 403


def test_token_of_one_org_never_reaches_another() -> None:
    client = _client()
    token_a = _token(client, "org-a")
    _token(client, "org-b")

    client.post(f"/inbound/{token_a}", content=RAW, headers=RFC822)
    _drain(client)

    assert _subjects(client, "org-a") == ["tape order"]
    assert _subjects(client, "org-b") == []


def test_extraction_is_audited_as_the_webhook() -> None:
    client = _client()
    token = _token(client)
    client.post(f"/inbound/{token}", content=RAW, headers=RFC822)
    _drain(client)

    event = client.get("/org/audit", headers=auth(ADMIN)).json()[0]

    assert (event["actor"], event["action"]) == ("inbound-webhook", "item.extracted")
    assert event["detail"] == {"source": "webhook"}


def test_token_is_not_in_the_job_payload() -> None:
    client = _client()
    token = _token(client)
    client.post(f"/inbound/{token}", content=RAW, headers=RFC822)

    jobs = client.app.state.jobs.list_recent("org-a")
    assert token not in str([j.payload for j in jobs])


def test_wrong_content_type_is_415() -> None:
    client = _client()
    token = _token(client)

    resp = client.post(f"/inbound/{token}", content="hi", headers={"Content-Type": "text/csv"})

    assert resp.status_code == 415


def test_broken_json_is_422() -> None:
    client = _client()
    token = _token(client)

    resp = client.post(
        f"/inbound/{token}", content="{not json", headers={"Content-Type": "application/json"}
    )

    assert resp.status_code == 422


def test_json_that_is_not_an_email_is_422() -> None:
    client = _client()
    token = _token(client)

    assert client.post(f"/inbound/{token}", json={"hello": "world"}).status_code == 422
    assert client.post(f"/inbound/{token}", json=["not", "an", "object"]).status_code == 422


def test_empty_raw_body_is_422() -> None:
    client = _client()
    token = _token(client)

    assert client.post(f"/inbound/{token}", content="", headers=RFC822).status_code == 422


def test_oversized_body_is_413() -> None:
    client = _client()
    token = _token(client)
    body = json.dumps({**POSTMARK, "TextBody": "x" * (MAX_INBOUND_BYTES + 1)})

    resp = client.post(
        f"/inbound/{token}", content=body, headers={"Content-Type": "application/json"}
    )

    assert resp.status_code == 413


def test_the_stored_message_is_the_bytes_that_arrived() -> None:
    """A GBK body sent 8-bit is not valid UTF-8; it must come back unchanged
    so the attachments and the text can still be read in their own charset."""
    client = _client()
    token = _token(client)
    body = (
        b"Subject: order\r\nMessage-ID: <gbk@customer.test>\r\n"
        b"Content-Type: text/plain; charset=gbk\r\nContent-Transfer-Encoding: 8bit\r\n\r\n"
        + "请发 20 箱".encode("gbk")
    )

    client.post(f"/inbound/{token}", content=body, headers=RFC822)

    queue = client.app.state.jobs
    job = queue.list_recent("org-a")[0]
    assert queue.get_email(job.payload["inbound_id"]).raw == body


def test_an_oversized_body_is_refused_before_it_is_read() -> None:
    """The declared length is enough to say no; the body is not buffered."""
    client = _client()
    token = _token(client)

    def body():
        yield b"Subject: s\r\n\r\n"
        raise AssertionError("the body was read")

    resp = client.post(
        f"/inbound/{token}",
        content=body(),
        headers={**RFC822, "Content-Length": str(MAX_INBOUND_BYTES + 1)},
    )

    assert resp.status_code == 413


def test_a_body_longer_than_it_claims_is_cut_off() -> None:
    client = _client()
    token = _token(client)

    def body():
        for _ in range(27):
            yield b"x" * (1024 * 1024)

    resp = client.post(f"/inbound/{token}", content=body(), headers=RFC822)

    assert resp.status_code == 413

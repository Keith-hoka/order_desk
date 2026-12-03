"""Attachments on the review screen, and uploading documents as an order."""

import base64

from builders import ADMIN, SECRET, auth
from fastapi.testclient import TestClient
from store_backend import install_stores
from test_api_live_extract import FakeApi, message
from test_attachments import pdf_bytes, png_bytes, xlsx_bytes

from order_desk.api.app import create_app
from order_desk.api.config import Settings
from order_desk.api.live_extract import ApiLiveExtractor

RFC822 = {"Content-Type": "message/rfc822"}


def _client(**settings) -> TestClient:
    values = {"adapter_model": "x", "vllm_base_url": "", "vllm_api_key": "", "jwt_secret": SECRET}
    app = create_app(Settings(**{**values, **settings}))
    install_stores(app, [])
    app.state.live_extractor = ApiLiveExtractor(FakeApi())
    return TestClient(app)


def _drain(client) -> None:
    while client.app.state.worker.run_once():
        pass


def _receive(client, raw: bytes, org_id="org-a") -> dict:
    """Deliver a message by webhook and return the item it became."""
    before = {it["id"] for it in client.get("/exceptions", headers=auth(org_id=org_id)).json()}
    token = client.post("/org/inbound-token", headers=auth(ADMIN, org_id=org_id)).json()["token"]
    client.post(f"/inbound/{token}", content=raw, headers=RFC822)
    _drain(client)
    items = client.get("/exceptions", headers=auth(org_id=org_id)).json()
    return next(it for it in items if it["id"] not in before)


def test_the_item_lists_its_documents_and_checks() -> None:
    client = _client()

    item = _receive(client, message(("po.pdf", pdf_bytes()), ("terms.docx", b"PK\x03\x04 nope")))

    assert [(d["filename"], d["status"]) for d in item["documents"]] == [
        ("po.pdf", "read"),
        ("terms.docx", "unread"),
    ]
    assert "attachment_unread" in [c["code"] for c in item["checks"]]


def test_an_attachment_is_served_safely() -> None:
    client = _client()
    pdf = pdf_bytes()
    item = _receive(client, message(("po.pdf", pdf)))

    resp = client.get(f"/exceptions/{item['id']}/attachments/0", headers=auth())

    assert resp.status_code == 200
    assert resp.content == pdf
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-security-policy"] == "sandbox; default-src 'none'"
    assert resp.headers["content-disposition"].startswith("inline")


def test_what_is_not_a_pdf_or_image_is_a_download_never_a_page() -> None:
    client = _client()
    html = b"<html><script>alert(1)</script></html>"
    item = _receive(client, message(("invoice.pdf", html)))

    resp = client.get(f"/exceptions/{item['id']}/attachments/0", headers=auth())

    assert resp.headers["content-type"].startswith("text/plain")
    assert resp.headers["content-disposition"].startswith("attachment")
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_another_org_cannot_fetch_the_attachment() -> None:
    client = _client()
    item = _receive(client, message(("po.pdf", pdf_bytes())))

    url = f"/exceptions/{item['id']}/attachments/0"
    assert client.get(url, headers=auth(org_id="org-b")).status_code == 404
    assert client.get(url).status_code == 401


def test_an_unknown_attachment_is_404() -> None:
    client = _client()
    item = _receive(client, message(("po.pdf", pdf_bytes())))

    assert client.get(f"/exceptions/{item['id']}/attachments/7", headers=auth()).status_code == 404
    assert client.get("/exceptions/nope/attachments/0", headers=auth()).status_code == 404


def test_a_spreadsheet_is_shown_as_a_table() -> None:
    client = _client()
    item = _receive(client, message(("form.xlsx", xlsx_bytes(2))))

    resp = client.get(f"/exceptions/{item['id']}/attachments/0/table", headers=auth())

    assert resp.json() == {"rows": [["SKU", "Qty"], ["SKU-0", "1"], ["SKU-1", "2"]]}
    pdf_item = _receive(client, message(("po.pdf", pdf_bytes()), subject="second"))
    not_a_table = client.get(f"/exceptions/{pdf_item['id']}/attachments/0/table", headers=auth())
    assert not_a_table.status_code == 400


def test_deleting_an_item_deletes_its_message() -> None:
    client = _client()
    item = _receive(client, message(("po.pdf", pdf_bytes())))
    queue = client.app.state.jobs
    inbound_id = queue.list_recent("org-a")[0].payload["inbound_id"]

    client.delete(f"/exceptions/{item['id']}", headers=auth())

    assert queue.get_email(inbound_id) is None


def _upload(client, *files: tuple[str, bytes], note: str = "", **kw):
    body = {
        "note": note,
        "files": [{"name": n, "content_base64": base64.b64encode(d).decode()} for n, d in files],
    }
    return client.post("/exceptions/upload", headers=auth(sub="ann@a.test", **kw), json=body)


def test_uploaded_documents_become_one_queued_message() -> None:
    client = _client()
    pdf, png = pdf_bytes(), png_bytes()

    resp = _upload(client, ("po.pdf", pdf), ("wechat.png", png), note="from WeChat")

    assert resp.status_code == 202
    assert resp.json()["kind"] == "extract_email"
    _drain(client)
    item = client.get("/exceptions", headers=auth()).json()[0]
    assert [d["filename"] for d in item["documents"]] == ["po.pdf", "wechat.png"]
    assert client.get(f"/exceptions/{item['id']}/attachments/1", headers=auth()).content == png
    seen = client.app.state.live_extractor._client.seen[0]
    assert "from WeChat" in seen["body"]


def test_an_upload_is_audited_as_an_upload_by_its_uploader() -> None:
    client = _client()
    _upload(client, ("po.pdf", pdf_bytes()))
    _drain(client)

    event = client.get("/org/audit", headers=auth(ADMIN)).json()[0]

    assert (event["actor"], event["action"], event["detail"]) == (
        "ann@a.test",
        "item.extracted",
        {"source": "upload"},
    )


def test_the_same_files_uploaded_twice_are_two_orders() -> None:
    client = _client()
    pdf = pdf_bytes()

    _upload(client, ("po.pdf", pdf))
    _upload(client, ("po.pdf", pdf))
    _drain(client)

    assert len(client.get("/exceptions", headers=auth()).json()) == 2


def test_an_empty_or_oversized_upload_is_refused() -> None:
    client = _client()

    assert _upload(client).status_code == 400
    big = ("big.pdf", b"%PDF-" + b"0" * (10 * 1024 * 1024 + 1))
    assert _upload(client, big).status_code == 413
    bad = client.post(
        "/exceptions/upload",
        headers=auth(),
        json={"note": "", "files": [{"name": "x.pdf", "content_base64": "not base64!!"}]},
    )
    assert bad.status_code == 400


def test_the_api_backend_needs_only_an_openai_key(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")

    client = TestClient(
        create_app(
            Settings(
                adapter_model="x",
                vllm_base_url="",
                vllm_api_key="",
                jwt_secret=SECRET,
                extraction_backend="api",
                extraction_model="some-model",
            )
        )
    )

    extractor = client.app.state.live_extractor
    assert isinstance(extractor, ApiLiveExtractor)
    assert extractor._client.model == "some-model"


def test_the_api_backend_without_a_key_is_not_configured(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = Settings(
        adapter_model="x",
        vllm_base_url="",
        vllm_api_key="",
        jwt_secret=SECRET,
        extraction_backend="api",
    )

    assert create_app(settings).state.live_extractor is None


def test_an_upload_is_capped_in_total_like_every_other_way_in() -> None:
    client = _client()
    three = [(f"p{n}.pdf", b"%PDF-" + b"0" * (9 * 1024 * 1024)) for n in range(3)]

    assert _upload(client, *three).status_code == 413

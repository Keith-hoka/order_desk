"""Review items from the API extraction path: checks, documents, examples."""

import imaplib
from email.message import EmailMessage
from types import SimpleNamespace

import pytest
from builders import FakeExtractor, FakeImap
from test_attachments import pdf_bytes, png_bytes
from test_extract_api import ORDER

from order_desk.api.audit_log import InMemoryAuditLog
from order_desk.api.config import Settings
from order_desk.api.live_extract import ApiLiveExtractor
from order_desk.api.master import InMemoryMasterStore
from order_desk.api.metering import InMemoryMeteringStore
from order_desk.api.org_settings import InMemoryOrgSettings
from order_desk.api.review_store import InMemoryReviewStore
from order_desk.api.users import InMemoryUserStore
from order_desk.extract_api.client import ApiEnvelope
from order_desk.jobs.handlers import build_handlers
from order_desk.jobs.queue import InMemoryJobQueue
from order_desk.review.checks import priority_of
from order_desk.review.priority import ReviewStatus


def envelope(**changes) -> ApiEnvelope:
    answer = {
        "email_class": "new_order",
        "order": ORDER,
        "unsure_fields": [],
        "order_count": 1,
        "order_source": "po.pdf",
        "customer_name_text": "Acme Electrical",
    }
    return ApiEnvelope.model_validate({**answer, **changes})


class FakeApi:
    """Stands in for ApiExtractClient: answers with a fixed envelope and
    remembers what it was shown."""

    def __init__(self, answer: ApiEnvelope | None = None) -> None:
        self.answer = answer or envelope()
        self.seen: list[dict] = []

    def extract(self, subject, body, documents, examples):
        self.seen.append(
            {"subject": subject, "body": body, "documents": documents, "examples": examples}
        )
        return self.answer


def message(*files: tuple[str, bytes], body: str = "see attached", subject: str = "PO") -> bytes:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = "buyer@acme.test"
    msg["Message-ID"] = f"<{subject}-{len(files)}@acme.test>"
    msg.set_content(body)
    for name, data in files:
        msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return msg.as_bytes()


def codes(item) -> list[str]:
    return [c["code"] for c in item.checks]


def test_an_order_in_a_pdf_becomes_an_item_with_its_document() -> None:
    api = FakeApi()

    pdf = pdf_bytes()

    item = ApiLiveExtractor(api).extract_raw(message(("po.pdf", pdf)), "EXC-1")

    assert item.extraction["customer_po_text"] == "PO-77"
    assert item.status == ReviewStatus.PENDING
    assert item.documents == [
        {
            "index": 0,
            "filename": "po.pdf",
            "media_type": "application/pdf",
            "size": len(pdf),
            "status": "read",
            "reason": None,
        }
    ]
    assert [d.kind for d in api.seen[0]["documents"]] == ["pdf"]
    assert (item.checks, item.priority, item.field_flags) == ([], 0.0, [])


def test_a_message_that_is_not_an_order_has_no_extraction() -> None:
    api = FakeApi(envelope(email_class="inquiry", order=None, order_count=0, order_source=None))

    item = ApiLiveExtractor(api).extract("price?", "what does it cost", "EXC-1")

    assert item.extraction is None
    assert item.checks == []


def test_a_missing_quantity_is_a_blocking_check() -> None:
    order = {**ORDER, "line_items": [{**ORDER["line_items"][0], "quantity": None}]}

    item = ApiLiveExtractor(FakeApi(envelope(order=order))).extract("s", "b", "EXC-1")

    assert item.checks == [
        {"code": "required_missing", "path": "line_items.0.quantity", "params": {}}
    ]
    assert item.priority == 10.0


def test_an_order_with_no_lines_is_a_blocking_check() -> None:
    item = ApiLiveExtractor(FakeApi(envelope(order={**ORDER, "line_items": []}))).extract(
        "s", "b", "EXC-1"
    )

    assert item.checks[0] == {"code": "required_missing", "path": "line_items", "params": {}}


def test_what_the_model_was_unsure_of_is_flagged_at_that_field() -> None:
    api = FakeApi(envelope(unsure_fields=["line_items.0.quantity", "customer_po_text"]))

    item = ApiLiveExtractor(api).extract("s", "b", "EXC-1")

    assert [(c["code"], c["path"]) for c in item.checks] == [
        ("model_unsure", "line_items.0.quantity"),
        ("model_unsure", "customer_po_text"),
    ]
    assert item.priority == 2.0
    assert item.field_flags == []  # never a made-up confidence number


def test_more_than_one_order_is_flagged_not_split() -> None:
    item = ApiLiveExtractor(FakeApi(envelope(order_count=3))).extract("s", "b", "EXC-1")

    assert item.checks == [{"code": "multiple_orders", "path": None, "params": {"count": 3}}]
    assert len(item.extraction["line_items"]) == 1


def test_an_attachment_that_was_not_read_is_named_with_the_reason() -> None:
    raw = message(("po.pdf", pdf_bytes()), ("terms.docx", b"PK\x03\x04 not a workbook"))

    item = ApiLiveExtractor(FakeApi()).extract_raw(raw, "EXC-1")

    assert item.checks == [
        {
            "code": "attachment_unread",
            "path": None,
            "params": {"filename": "terms.docx", "reason": "unsupported type"},
        }
    ]
    assert item.priority == 4.0
    assert item.documents[1]["status"] == "unread"


def test_a_truncated_attachment_says_so() -> None:
    item = ApiLiveExtractor(FakeApi()).extract_raw(message(("long.pdf", pdf_bytes(12))), "EXC-1")

    assert codes(item) == ["attachment_truncated"]
    assert "first 10 of 12 pages" in item.checks[0]["params"]["reason"]


def test_checks_weigh_blocking_over_attachments_over_unsure() -> None:
    def chk(code):
        return {"code": code, "path": None, "params": {}}

    assert priority_of([chk("required_missing")]) == 10.0
    assert priority_of([chk("attachment_unread"), chk("model_unsure")]) == 5.0
    assert priority_of([]) == 0.0


# --- through the worker's handlers ---


@pytest.fixture
def state(monkeypatch):
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeImap)
    return SimpleNamespace(
        live_extractor=ApiLiveExtractor(FakeApi()),
        review_store=InMemoryReviewStore([]),
        jobs=InMemoryJobQueue(),
        audit=InMemoryAuditLog(),
        master=InMemoryMasterStore(),
        users=InMemoryUserStore(),
        org_settings=InMemoryOrgSettings(),
        metering=InMemoryMeteringStore(),
        settings=Settings(adapter_model="x", vllm_base_url="", vllm_api_key="", jwt_secret=""),
    )


def _run(state, job):
    return build_handlers(state)[job.kind](job)


def _receive(state, raw: bytes, org_id="org-a", key=None):
    job = state.jobs.enqueue_email(org_id, key or str(hash(raw)), "webhook", raw, "inbound-webhook")
    return state.review_store.get_item(_run(state, job)["item_id"])


def test_the_item_remembers_its_message(state) -> None:
    raw = message(("po.pdf", pdf_bytes()))

    item = _receive(state, raw)

    assert state.jobs.get_email(item.inbound_id).raw == raw


def test_examples_are_the_orgs_own_approved_orders_as_corrected(state) -> None:
    first = _receive(state, message(body="5 reels of 2.5mm cable", subject="old"))
    state.review_store.submit_review(
        first.id, ReviewStatus.EDITED, {"customer_po_text": "PO-FIXED"}
    )
    state.review_store.submit_review(first.id, ReviewStatus.APPROVED, {})
    other_org = _receive(state, message(body="other org order", subject="x"), org_id="org-b")
    state.review_store.submit_review(other_org.id, ReviewStatus.APPROVED, {})
    _receive(state, message(body="still pending", subject="pending"))

    _receive(state, message(body="new order", subject="new"))

    (example,) = state.live_extractor._client.seen[-1]["examples"]
    assert "5 reels of 2.5mm cable" in example.input_text
    assert example.order["customer_po_text"] == "PO-FIXED"


def test_examples_are_capped(state) -> None:
    state.settings = Settings(
        adapter_model="x", vllm_base_url="", vllm_api_key="", jwt_secret="", fewshot_max=2
    )
    for n in range(4):
        item = _receive(state, message(body=f"order number {n}", subject=f"s{n}"))
        state.review_store.submit_review(item.id, ReviewStatus.APPROVED, {})

    _receive(state, message(body="new order", subject="new"))

    assert len(state.live_extractor._client.seen[-1]["examples"]) == 2


def test_the_adapter_path_says_when_attachments_were_not_read(state) -> None:
    state.live_extractor = FakeExtractor()

    item = _receive(state, message(("po.pdf", pdf_bytes()), ("photo.png", png_bytes())))

    assert codes(item) == ["attachments_not_read"]
    assert item.checks[0]["params"] == {"count": 2}
    assert [d["status"] for d in item.documents] == ["unread", "unread"]
    assert item.priority >= 4.0


def test_the_adapter_path_is_untouched_without_attachments(state) -> None:
    state.live_extractor = FakeExtractor()

    item = _receive(state, message())

    assert (item.checks, item.documents) == ([], [])


FORWARDED = (
    b"Subject: Fwd: order\r\nFrom: Sales <sales@wholesaler.test>\r\n"
    b"Message-ID: <fwd-1@wholesaler.test>\r\n\r\nsee below\r\n\r\n"
    b"---------- Forwarded message ---------\r\nFrom: Tony <tony@harbour.test>\r\n"
    b"Subject: order for Friday\r\n\r\nHi, please send 40 lengths of 20mm conduit.\r\n"
)


def test_a_colleagues_forward_is_read_as_the_customers_message(state) -> None:
    from order_desk.api.users import UserRecord

    state.users.add(UserRecord("sales@wholesaler.test", "org-a", "admin"), None)

    item = _receive(state, FORWARDED)

    seen = state.live_extractor._client.seen[-1]
    assert item.sender == "Tony <tony@harbour.test>"
    assert seen["subject"] == "order for Friday"
    assert "40 lengths of 20mm conduit" in seen["body"] and "see below" not in seen["body"]


def test_a_customers_own_forward_is_left_as_it_is(state) -> None:
    """Only the org's own staff forwarding is unwrapped."""
    item = _receive(state, FORWARDED)

    assert item.sender == "Sales <sales@wholesaler.test>"


def test_the_name_on_the_document_finds_the_customer(state) -> None:
    from order_desk.api.master import MasterCustomer

    state.master.upsert_customers("org-a", [MasterCustomer("C001", "Acme Electrical Pty Ltd")])

    item = _receive(state, message(body="order attached"))

    assert item.customer_name_text == "Acme Electrical"
    assert item.resolution["customer"] == {
        "code": "C001",
        "name": "Acme Electrical Pty Ltd",
        "method": "name",
    }

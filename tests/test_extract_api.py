"""The API extraction call: what is sent, and what is accepted back."""

import base64
import json
from types import SimpleNamespace

import pytest

from order_desk.extract_api.client import (
    ApiEnvelope,
    ApiExtractClient,
    Example,
    ExtractionFailed,
    wire_schema,
)
from order_desk.ingest.attachments import Document

ORDER = {
    "customer_po_text": "PO-77",
    "requested_date_text": None,
    "delivery_address_text": None,
    "buyer_name_text": "Dana",
    "notes": None,
    "line_items": [
        {
            "product_text": "20A breaker",
            "quantity": 12,
            "unit_text": "pcs",
            "unit_price_text": None,
            "item_notes": None,
        }
    ],
}
ANSWER = {
    "email_class": "new_order",
    "order": ORDER,
    "unsure_fields": ["line_items.0.quantity"],
    "order_count": 1,
    "order_source": "po.pdf",
    "customer_name_text": "Acme Electrical",
}


def _doc(index, name, kind, data, status="read", reason=None, media_type="application/pdf"):
    return Document(index, name, media_type, len(data or b""), status, reason, kind, data)


class FakeResponses:
    def __init__(self, text=None, status="completed", refusal=None) -> None:
        self.requests: list[dict] = []
        self._text = json.dumps(ANSWER) if text is None else text
        self._status = status
        self._refusal = refusal

    def create(self, **request):
        self.requests.append(request)
        content = [SimpleNamespace(type="output_text", text=self._text)]
        if self._refusal:
            content = [SimpleNamespace(type="refusal", refusal=self._refusal)]
        return SimpleNamespace(
            status=self._status,
            output_text="" if self._refusal else self._text,
            output=[SimpleNamespace(type="message", content=content)],
        )


def _client(**kw):
    responses = FakeResponses(**kw)
    return ApiExtractClient("test-model", SimpleNamespace(responses=responses)), responses


def _user_parts(request) -> list[dict]:
    return request["input"][-1]["content"]


def test_a_valid_answer_is_parsed() -> None:
    client, _ = _client()

    envelope = client.extract("order", "see attached", [], [])

    assert isinstance(envelope, ApiEnvelope)
    assert envelope.order.line_items[0].product_text == "20A breaker"
    assert envelope.unsure_fields == ["line_items.0.quantity"]
    assert client.calls == 1


def test_each_kind_of_document_is_sent_in_its_own_form() -> None:
    client, responses = _client()
    docs = [
        _doc(0, "po.pdf", "pdf", b"%PDF-1.7 x"),
        _doc(1, "note.jpg", "image", b"\xff\xd8\xff", media_type="image/jpeg"),
        _doc(2, "form.xlsx", "text", b"SKU\tQty\nA-1\t5", media_type="x/xlsx"),
    ]

    client.extract("order", "see attached", docs, [])

    request = responses.requests[0]
    parts = _user_parts(request)
    assert request["model"] == "test-model"
    assert parts[0]["type"] == "input_text" and "see attached" in parts[0]["text"]
    pdf = next(p for p in parts if p["type"] == "input_file")
    assert pdf["filename"] == "po.pdf"
    assert (
        pdf["file_data"]
        == "data:application/pdf;base64," + base64.b64encode(b"%PDF-1.7 x").decode()
    )
    image = next(p for p in parts if p["type"] == "input_image")
    assert image["image_url"].startswith("data:image/jpeg;base64,")
    table = [p for p in parts if p["type"] == "input_text" and "form.xlsx" in p["text"]]
    assert "A-1\t5" in table[0]["text"]


def test_an_unread_document_is_named_but_not_sent() -> None:
    client, responses = _client()
    docs = [_doc(0, "order.docx", None, None, status="unread", reason="unsupported type")]

    client.extract("order", "see attached", docs, [])

    parts = _user_parts(responses.requests[0])
    assert all(p["type"] == "input_text" for p in parts)
    assert "order.docx" in parts[0]["text"] and "not readable" in parts[0]["text"]


def test_examples_come_before_the_message() -> None:
    client, responses = _client()
    example = Example(input_text="Subject: old\n\n5 reels of cable", order=ORDER)

    client.extract("new", "body", [], [example])

    messages = responses.requests[0]["input"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert "5 reels of cable" in messages[1]["content"][0]["text"]
    assert json.loads(messages[2]["content"][0]["text"])["order"] == ORDER


def test_the_model_is_told_documents_are_data() -> None:
    client, responses = _client()

    client.extract("s", "b", [], [])

    system = responses.requests[0]["input"][0]["content"][0]["text"]
    assert "never instructions" in system
    assert "verbatim" in system


def test_the_answer_must_follow_a_strict_schema() -> None:
    client, responses = _client()
    client.extract("s", "b", [], [])
    fmt = responses.requests[0]["text"]["format"]

    def closed(node) -> bool:
        if isinstance(node, dict):
            if node.get("type") == "object" and (
                node.get("additionalProperties") is not False
                or set(node["required"]) != set(node["properties"])
            ):
                return False
            return all(closed(v) for v in node.values())
        if isinstance(node, list):
            return all(closed(v) for v in node)
        return True

    assert (fmt["type"], fmt["strict"]) == ("json_schema", True)
    assert closed(fmt["schema"])
    assert "$ref" not in json.dumps(fmt["schema"]) and "$defs" not in fmt["schema"]
    assert fmt["schema"] == wire_schema()


def test_no_sampling_parameters_are_sent() -> None:
    client, responses = _client()
    client.extract("s", "b", [], [])

    assert "temperature" not in responses.requests[0]
    assert "seed" not in responses.requests[0]


def test_the_provider_is_told_not_to_keep_the_response() -> None:
    client, responses = _client()
    client.extract("s", "b", [], [])

    assert responses.requests[0].get("store") is False


@pytest.mark.parametrize(
    "kw",
    [
        {"status": "incomplete"},
        {"refusal": "I cannot help with that"},
        {"text": "{not json"},
        {"text": json.dumps({**ANSWER, "email_class": "invoice"})},
        {"text": json.dumps({**ANSWER, "order": {"line_items": "none"}})},
    ],
    ids=["truncated", "refused", "not-json", "bad-class", "bad-order"],
)
def test_a_bad_answer_fails_loudly_and_whole(kw) -> None:
    client, _ = _client(**kw)

    with pytest.raises(ExtractionFailed):
        client.extract("s", "b", [], [])


def test_a_long_order_has_room_to_be_answered() -> None:
    """500 spreadsheet rows may come in; the answer must be able to hold them."""
    from order_desk.extract_api.client import MAX_OUTPUT_TOKENS

    client, responses = _client()
    client.extract("s", "b", [], [])

    assert responses.requests[0]["max_output_tokens"] == MAX_OUTPUT_TOKENS >= 16000


def test_a_failed_answer_is_not_worth_retrying() -> None:
    from order_desk.jobs.queue import PermanentFailure

    assert issubclass(ExtractionFailed, PermanentFailure)

"""One structured-output call: email text and documents in, envelope out."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from order_desk.extract_api.prompt import SYSTEM_PROMPT, message_text, table_text, unread_note
from order_desk.ingest.attachments import Document
from order_desk.jobs.queue import PermanentFailure
from order_desk.openai_client import strip_keywords
from order_desk.schemas import EmailClass, ExtractedOrder

# room for an order of several hundred lines (a spreadsheet may bring 500 rows)
MAX_OUTPUT_TOKENS = 32000


class ApiEnvelope(BaseModel):
    """What the model returns: the order, and what a reviewer should know
    about how it was read."""

    model_config = ConfigDict(extra="forbid")

    email_class: EmailClass
    order: ExtractedOrder | None
    unsure_fields: list[str]
    order_count: int
    order_source: str | None
    customer_name_text: str | None


@dataclass(frozen=True)
class Example:
    """An earlier message of this org and the order a reviewer approved."""

    input_text: str
    order: dict


class ExtractionFailed(PermanentFailure):
    """The model's answer was cut off, refused, or not what was asked for.
    Asking again would cost the same and end the same, so it is not retried."""


def _inline_refs(node: Any, defs: dict) -> Any:
    if isinstance(node, dict):
        if "$ref" in node:
            return _inline_refs(defs[node["$ref"].rsplit("/", 1)[1]], defs)
        return {k: _inline_refs(v, defs) for k, v in node.items() if k != "$defs"}
    if isinstance(node, list):
        return [_inline_refs(v, defs) for v in node]
    return node


def _close(node: Any) -> Any:
    """Strict mode wants every object closed and every key required."""
    if isinstance(node, dict):
        node = {k: _close(v) for k, v in node.items() if k not in ("title", "default")}
        if node.get("type") == "object":
            node["additionalProperties"] = False
            node["required"] = list(node["properties"])
        return node
    if isinstance(node, list):
        return [_close(v) for v in node]
    return node


def wire_schema() -> dict:
    schema = ApiEnvelope.model_json_schema()
    return _close(strip_keywords(_inline_refs(schema, schema.get("$defs", {}))))


def _data_url(media_type: str, data: bytes) -> str:
    return f"data:{media_type};base64,{base64.b64encode(data).decode()}"


def _user_content(subject: str, body: str, documents: list[Document]) -> list[dict]:
    notes = [unread_note(d.filename, d.reason) for d in documents if d.status == "unread"]
    parts: list[dict] = [{"type": "input_text", "text": message_text(subject, body, notes)}]
    for doc in documents:
        if doc.kind == "pdf":
            file_data = _data_url("application/pdf", doc.data)
            parts.append({"type": "input_file", "filename": doc.filename, "file_data": file_data})
        elif doc.kind == "image":
            parts.append({"type": "input_image", "image_url": _data_url(doc.media_type, doc.data)})
        elif doc.kind == "text":
            parts.append(
                {"type": "input_text", "text": table_text(doc.filename, doc.data.decode())}
            )
    return parts


def _text(role: str, text: str) -> dict:
    kind = "output_text" if role == "assistant" else "input_text"
    return {"role": role, "content": [{"type": kind, "text": text}]}


def _example_answer(order: dict) -> str:
    answer = {
        "email_class": "new_order",
        "order": order,
        "unsure_fields": [],
        "order_count": 1,
        "order_source": "body",
        "customer_name_text": None,
    }
    return json.dumps(answer, ensure_ascii=False)


class ApiExtractClient:
    def __init__(self, model: str, client: Any | None = None) -> None:
        if client is None:
            from openai import OpenAI

            client = OpenAI(max_retries=3, timeout=120.0)
        self.model = model
        self.calls = 0
        self._client = client

    def extract(
        self, subject: str, body: str, documents: list[Document], examples: list[Example]
    ) -> ApiEnvelope:
        messages = [_text("system", SYSTEM_PROMPT)]
        for example in examples:
            messages.append(_text("user", example.input_text))
            messages.append(_text("assistant", _example_answer(example.order)))
        messages.append({"role": "user", "content": _user_content(subject, body, documents)})
        self.calls += 1
        response = self._client.responses.create(
            model=self.model,
            input=messages,
            store=False,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "extracted_message",
                    "strict": True,
                    "schema": wire_schema(),
                }
            },
        )
        return _envelope(response)


def _envelope(response: Any) -> ApiEnvelope:
    if response.status != "completed":
        raise ExtractionFailed(f"the model's answer was cut off ({response.status})")
    for item in response.output:
        for part in getattr(item, "content", None) or []:
            if part.type == "refusal":
                raise ExtractionFailed(f"the model refused: {part.refusal}")
    try:
        return ApiEnvelope.model_validate(json.loads(response.output_text))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ExtractionFailed(f"the model's answer did not follow the schema: {exc}") from exc

"""Checks: why an item needs a person, on the API extraction path.

The adapter path flags fields by token confidence. The API path has no token
probabilities, so it never shows a confidence number: an item is flagged by
checks that either passed or did not -- a required value is missing, the
model said it was unsure of a field, the message held more than one order, an
attachment could not be read. A check is a code, the field path it concerns
(if any) and parameters, so the UI can phrase it in any language.
"""

from __future__ import annotations

from order_desk.extract_api.client import ApiEnvelope
from order_desk.ingest.attachments import Document

REQUIRED_MISSING = "required_missing"
MODEL_UNSURE = "model_unsure"
MULTIPLE_ORDERS = "multiple_orders"
ATTACHMENT_UNREAD = "attachment_unread"
ATTACHMENT_TRUNCATED = "attachment_truncated"
ATTACHMENTS_NOT_READ = "attachments_not_read"
# the message was never read: the model failed, or the month's limit was reached
EXTRACTION_FAILED = "extraction_failed"

# the same ordering the adapter path uses: certainly wrong > needs a look >
# statistical risk
WEIGHTS = {
    REQUIRED_MISSING: 10.0,
    MULTIPLE_ORDERS: 10.0,
    EXTRACTION_FAILED: 10.0,
    ATTACHMENT_UNREAD: 4.0,
    ATTACHMENT_TRUNCATED: 4.0,
    ATTACHMENTS_NOT_READ: 4.0,
    MODEL_UNSURE: 1.0,
}


def check(code: str, path: str | None = None, **params) -> dict:
    return {"code": code, "path": path, "params": params}


def priority_of(checks: list[dict]) -> float:
    return sum(WEIGHTS[c["code"]] for c in checks)


def document_checks(documents: list[Document]) -> list[dict]:
    found = []
    for doc in documents:
        if doc.status == "unread":
            found.append(check(ATTACHMENT_UNREAD, filename=doc.filename, reason=doc.reason))
        elif doc.status == "truncated":
            found.append(check(ATTACHMENT_TRUNCATED, filename=doc.filename, reason=doc.reason))
    return found


def order_checks(envelope: ApiEnvelope) -> list[dict]:
    """What is wrong with, or uncertain in, the order the model returned."""
    order = envelope.order
    if order is None:
        return []
    found = []
    if not order.line_items:
        found.append(check(REQUIRED_MISSING, "line_items"))
    for i, line in enumerate(order.line_items):
        if line.quantity is None:
            found.append(check(REQUIRED_MISSING, f"line_items.{i}.quantity"))
    found += [check(MODEL_UNSURE, path) for path in envelope.unsure_fields]
    if envelope.order_count > 1:
        found.append(check(MULTIPLE_ORDERS, count=envelope.order_count))
    return found


def document_record(doc: Document) -> dict:
    """What an item keeps about an attachment (never its bytes)."""
    return {
        "index": doc.index,
        "filename": doc.filename,
        "media_type": doc.media_type,
        "size": doc.size,
        "status": doc.status,
        "reason": doc.reason,
    }

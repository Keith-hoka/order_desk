"""Live extraction for the review UI.

Runs one pasted email through the real pipeline -- OpenAI-prompted routing,
then the fine-tuned adapter on Modal via vLLM -- and shapes the result into a
ReviewItem the exception queue can serve. The pipeline graph is compiled once
at startup; each call is a synchronous invoke (the adapter endpoint may cold
start, so the first call can be slow).
"""

from __future__ import annotations

from pathlib import Path

from order_desk.calibration import IsotonicCalibrator
from order_desk.review.priority import ReviewItem, build_review_item

DEFAULT_CALIBRATOR = Path("docs/phase4_calibrator.json")


class LiveExtractor:
    def __init__(
        self,
        classifier_model: str,
        adapter_model: str,
        vllm_base_url: str,
        vllm_api_key: str,
        calibrator_path: Path | str = DEFAULT_CALIBRATOR,
    ) -> None:
        from order_desk.pipeline.build import build_production_pipeline

        self._app = build_production_pipeline(
            classifier_model, adapter_model, vllm_base_url, vllm_api_key
        )
        self._calibrator = IsotonicCalibrator.load(Path(calibrator_path))

    def extract(self, subject: str, body: str, item_id: str) -> ReviewItem:
        from order_desk.pipeline.build import run_email

        state = run_email(self._app, subject, body)
        return build_review_item(state, self._calibrator, item_id)

    def extract_raw(self, raw: str | bytes, item_id: str) -> ReviewItem:
        """Standardize a raw RFC822 message (as received), then extract."""
        from order_desk.ingest.run import process_raw

        state = process_raw(self._app, raw)
        return build_review_item(state, self._calibrator, item_id)


class ApiLiveExtractor:
    """Extraction through a model API that reads the attachments too.

    One call returns the email class and the order, so an order that exists
    only in a PDF or a photo is not routed away by a body-only classifier.
    The item is flagged by checks, never by a confidence number: this path
    has no token probabilities to calibrate.
    """

    wants_examples = True

    def __init__(self, client) -> None:
        self._client = client

    def extract(self, subject: str, body: str, item_id: str, examples=()) -> ReviewItem:
        return self._item(subject, body, [], item_id, examples)

    def extract_raw(
        self, raw: bytes, item_id: str, examples=(), own_domains=frozenset()
    ) -> ReviewItem:
        """Read a stored message. One forwarded by the org's own staff is
        read as the original: its sender is the customer, its body the order."""
        from email.utils import parseaddr

        from order_desk.ingest.attachments import documents_of
        from order_desk.ingest.standardize import clean_body, standardize_email
        from order_desk.review.resolution import is_own

        std = standardize_email(raw)
        sender, subject, body = std.sender, std.subject, std.body
        own = is_own(parseaddr(sender)[1].lower(), set(own_domains))
        if own and std.forwarded is not None:
            sender, body = std.forwarded.sender, clean_body(std.forwarded.body)
            subject = std.forwarded.subject or subject
        item = self._item(subject, body, documents_of(raw), item_id, examples)
        item.asks = list(std.asks)
        item.sender = sender or None
        return item

    def _item(self, subject, body, documents, item_id, examples) -> ReviewItem:
        from order_desk.review.checks import (
            document_checks,
            document_record,
            order_checks,
            priority_of,
        )

        envelope = self._client.extract(subject, body, documents, list(examples))
        checks = order_checks(envelope) + document_checks(documents)
        return ReviewItem(
            id=item_id,
            subject=subject,
            body=body,
            extraction=envelope.order.model_dump() if envelope.order else None,
            field_flags=[],
            asks=[],
            violations=[],
            priority=priority_of(checks),
            checks=checks,
            documents=[document_record(d) for d in documents],
            customer_name_text=envelope.customer_name_text,
        )

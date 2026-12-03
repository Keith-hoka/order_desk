"""The exception queue in the database.

Each decision is one row update inside a transaction, so two reviewers acting
at once cannot erase each other -- the file store rewrote the whole queue on
every review. The decision rules themselves are not restated here: this store
applies the same record_review the in-memory store does.
"""

from __future__ import annotations

from dataclasses import asdict

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from order_desk.api.review_store import record_review, stamp_legacy_receipt
from order_desk.db.models import ReviewItemRow
from order_desk.review.priority import FieldFlag, ReviewItem, ReviewStatus


def _to_item(row: ReviewItemRow) -> ReviewItem:
    return ReviewItem(
        id=row.id,
        subject=row.subject,
        body=row.body,
        extraction=row.extraction,
        field_flags=[FieldFlag(**f) for f in row.field_flags],
        asks=list(row.asks),
        violations=list(row.violations),
        priority=row.priority,
        status=ReviewStatus(row.status),
        edits=dict(row.edits),
        org_id=row.org_id,
        fulfillment=row.fulfillment,
        checks=list(row.checks or []),
        documents=list(row.documents or []),
        inbound_id=row.inbound_id,
        sender=row.sender,
        customer_name_text=row.customer_name_text,
        picks=dict(row.picks or {}),
        resolution=row.resolution,
    )


def _to_row(item: ReviewItem) -> ReviewItemRow:
    return ReviewItemRow(
        id=item.id,
        org_id=item.org_id,
        subject=item.subject,
        body=item.body,
        extraction=item.extraction,
        field_flags=[asdict(f) for f in item.field_flags],
        asks=list(item.asks),
        violations=list(item.violations),
        priority=item.priority,
        status=item.status.value,
        edits=dict(item.edits),
        fulfillment=item.fulfillment,
        checks=list(item.checks),
        documents=list(item.documents),
        inbound_id=item.inbound_id,
        sender=item.sender,
        customer_name_text=item.customer_name_text,
        picks=dict(item.picks),
        resolution=item.resolution,
    )


class SqlReviewStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def list_items(self, org_id: str | None = None) -> list[ReviewItem]:
        stmt = select(ReviewItemRow).order_by(ReviewItemRow.priority.desc(), ReviewItemRow.id)
        if org_id is not None:
            stmt = stmt.where(ReviewItemRow.org_id == org_id)
        with Session(self._engine) as session:
            return [_to_item(row) for row in session.scalars(stmt)]

    def get_item(self, item_id: str, org_id: str | None = None) -> ReviewItem | None:
        with Session(self._engine) as session:
            row = session.get(ReviewItemRow, item_id)
            if row is None or (org_id is not None and row.org_id != org_id):
                return None
            return _to_item(row)

    def submit_review(
        self,
        item_id: str,
        action: ReviewStatus,
        edits: dict[str, str],
        org_id: str | None = None,
    ) -> ReviewItem | None:
        with Session(self._engine) as session, session.begin():
            # the row lock makes read-decide-write atomic against a second
            # reviewer on the same item (Postgres; SQLite serialises writers)
            row = session.get(ReviewItemRow, item_id, with_for_update=True)
            if row is None or (org_id is not None and row.org_id != org_id):
                return None
            item = _to_item(row)
            record_review(item, action, edits)
            row.status = item.status.value
            row.edits = item.edits
            return item

    def record_fulfillment(self, item_id: str, fulfillment: dict) -> None:
        with Session(self._engine) as session, session.begin():
            session.get(ReviewItemRow, item_id).fulfillment = fulfillment

    def add_item(self, item: ReviewItem) -> None:
        with Session(self._engine) as session, session.begin():
            session.add(_to_row(stamp_legacy_receipt(item)))

    def save_resolution(self, item: ReviewItem) -> None:
        with Session(self._engine) as session, session.begin():
            row = session.get(ReviewItemRow, item.id)
            row.picks = dict(item.picks)
            row.resolution = item.resolution
            row.checks = list(item.checks)
            row.priority = item.priority

    def delete_item(self, item_id: str) -> None:
        with Session(self._engine) as session, session.begin():
            row = session.get(ReviewItemRow, item_id)
            if row is not None:
                session.delete(row)

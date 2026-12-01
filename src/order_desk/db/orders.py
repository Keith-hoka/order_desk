"""Approved orders in the database, and the batches they were exported in.

The order sink in database mode: an approval writes an order row here. An
export takes every waiting order into a batch in one transaction, so an order
is in at most one batch however many admins press the button at once. An
order that amends one already exported is set aside as "changed after
export": it must not go out looking like a new order.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from order_desk.db.models import ExportBatchRow, OrderRow
from order_desk.fulfillment.erp import ErpOrder, OrderReceipt, OrderSink


def _order(row: OrderRow) -> dict:
    return {
        "order_id": row.id,
        "item_id": row.item_id,
        "order_date": row.order_date,
        "customer_code": row.customer_code,
        "customer_name": row.customer_name,
        "customer_po": row.customer_po,
        "delivery_address": row.delivery_address,
        "buyer_name": row.buyer_name,
        "notes": row.notes,
        "amends": row.amends,
        "lines": row.lines,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat(),
    }


def _batch(row: ExportBatchRow) -> dict:
    return {
        "id": row.id,
        "profile": row.profile,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat(),
        "order_count": row.order_count,
    }


class SqlOrderStore:
    def __init__(self, engine: Engine, also: OrderSink | None = None) -> None:
        self._engine = engine
        self._also = also  # the sink file, when one is configured too

    def submit(self, order: ErpOrder) -> OrderReceipt:
        now = datetime.now(UTC)
        order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        lines = [
            {
                "sku": line.sku,
                "product_name": line.product_name,
                "quantity": line.quantity,
                "unit": line.unit,
                "unit_price_cents": line.unit_price_cents,
            }
            for line in order.lines
        ]
        with Session(self._engine) as session, session.begin():
            amended = (
                session.get(OrderRow, order.amends, with_for_update=True) if order.amends else None
            )
            # a correction of a correction of an exported order is still one
            exported = amended is not None and (
                amended.batch_id is not None or amended.changed_after_export
            )
            if amended is not None and amended.batch_id is None:
                amended.superseded = True  # never exported: this order takes its place
            session.add(
                OrderRow(
                    id=order_id,
                    org_id=order.org_id,
                    item_id=order.item_id,
                    order_date=order.order_date or now.date().isoformat(),
                    customer_code=order.customer_code,
                    customer_name=order.customer_name,
                    customer_po=order.customer_po,
                    delivery_address=order.delivery_address,
                    buyer_name=order.buyer_name,
                    notes=order.notes,
                    amends=order.amends,
                    lines=lines,
                    total_cents=order.total_cents,
                    created_by=order.created_by,
                    created_at=now,
                    changed_after_export=exported,
                    superseded=False,
                )
            )
        if self._also is not None:
            self._also.submit(order)
        return OrderReceipt(order_id, "accepted", now.isoformat(), order.total_cents)

    def _open(self, org_id: str, changed: bool):
        return (
            select(OrderRow)
            .where(
                OrderRow.org_id == org_id,
                OrderRow.batch_id.is_(None),
                OrderRow.superseded.is_(False),
                OrderRow.changed_after_export.is_(changed),
            )
            .order_by(OrderRow.created_at, OrderRow.id)
        )

    def waiting(self, org_id: str) -> list[dict]:
        with Session(self._engine) as session:
            return [_order(row) for row in session.scalars(self._open(org_id, changed=False))]

    def changed(self, org_id: str) -> list[dict]:
        """Orders that amend one already exported: for a person to handle."""
        with Session(self._engine) as session:
            return [_order(row) for row in session.scalars(self._open(org_id, changed=True))]

    def create_batch(self, org_id: str, profile: str, actor: str) -> dict | None:
        """Take every waiting order into a new batch; None when none waits."""
        batch_id = uuid.uuid4().hex
        with Session(self._engine) as session, session.begin():
            # one statement claims the orders: two exports at once cannot both
            # take the same one
            claimed = session.execute(
                update(OrderRow)
                .where(
                    OrderRow.org_id == org_id,
                    OrderRow.batch_id.is_(None),
                    OrderRow.superseded.is_(False),
                    OrderRow.changed_after_export.is_(False),
                )
                .values(batch_id=batch_id)
            ).rowcount
            if claimed == 0:
                return None
            row = ExportBatchRow(
                id=batch_id,
                org_id=org_id,
                profile=profile,
                created_by=actor,
                created_at=datetime.now(UTC),
                order_count=claimed,
            )
            session.add(row)
            session.flush()
            return _batch(row)

    def batches(self, org_id: str) -> list[dict]:
        stmt = (
            select(ExportBatchRow)
            .where(ExportBatchRow.org_id == org_id)
            .order_by(ExportBatchRow.created_at.desc())
        )
        with Session(self._engine) as session:
            return [_batch(row) for row in session.scalars(stmt)]

    def get_batch(self, org_id: str, batch_id: str) -> dict | None:
        with Session(self._engine) as session:
            row = session.get(ExportBatchRow, batch_id)
            return _batch(row) if row is not None and row.org_id == org_id else None

    def batch_orders(self, org_id: str, batch_id: str) -> list[dict] | None:
        """The batch's orders, oldest first; None for another org's batch."""
        if self.get_batch(org_id, batch_id) is None:
            return None
        stmt = (
            select(OrderRow)
            .where(OrderRow.org_id == org_id, OrderRow.batch_id == batch_id)
            .order_by(OrderRow.created_at, OrderRow.id)
        )
        with Session(self._engine) as session:
            return [_order(row) for row in session.scalars(stmt)]

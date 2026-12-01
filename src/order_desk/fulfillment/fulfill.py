"""Fulfillment service: resolve, submit to ERP, notify (Phase 8).

Ties the three pieces together for an approved order: resolve product mentions
to SKUs, build the ERP order (blocking on unresolved or invalid quantities per
decision B), submit it to the sink if clean, and notify either way. This is the
last leg of the workflow -- from "a reviewer approved it" to "it is in the ERP
and the right people know," or "it is held for manual mapping."
"""

from __future__ import annotations

from dataclasses import dataclass, field

from order_desk.catalog import Catalog, load_catalog
from order_desk.fulfillment.erp import OrderSink, build_erp_order
from order_desk.fulfillment.notify import (
    Notification,
    Notifier,
    NotifyEvent,
    needs_mapping_message,
    order_submitted_message,
)
from order_desk.fulfillment.resolve import resolve_order
from order_desk.schemas import ExtractedOrder


@dataclass
class FulfillResult:
    submitted: bool
    order_id: str | None
    reason: str  # "submitted" | "held_for_mapping"
    unresolved: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)  # quantity-rule violations
    # notification is best-effort: a broken webhook must not void the receipt
    # of an order that IS in the ERP, so the failure is reported here instead
    notify_error: str | None = None


def _notify(notifier: Notifier, notification: Notification) -> str | None:
    try:
        notifier.send(notification)
        return None
    except Exception as exc:
        return str(exc)


def fulfill_order(
    extraction_dict: dict,
    sink: OrderSink,
    notifier: Notifier,
    catalog: Catalog | None = None,
    amends: str | None = None,
) -> FulfillResult:
    """Resolve, build, submit-or-hold, and notify for one approved order.

    `amends` marks the order as a revision of an already-submitted one, so the
    ERP records it as an amendment rather than an unrelated duplicate.
    """
    catalog = catalog or load_catalog()
    extraction = ExtractedOrder.model_validate(extraction_dict)
    resolved = resolve_order(extraction, catalog)
    result = build_erp_order(resolved, extraction, catalog)

    if result.ok and result.order is not None:
        result.order.amends = amends
        receipt = sink.submit(result.order)
        notify_error = _notify(
            notifier,
            Notification(
                event=NotifyEvent.ORDER_SUBMITTED,
                text=order_submitted_message(
                    po=result.order.customer_po,
                    order_id=receipt.order_id,
                    n_lines=len(result.order.lines),
                    total_cents=result.order.total_cents,
                ),
            ),
        )
        return FulfillResult(
            submitted=True,
            order_id=receipt.order_id,
            reason="submitted",
            notify_error=notify_error,
        )

    issue_strs = [f"{i.sku} {i.kind} (qty {i.quantity})" for i in result.quantity_issues]
    notify_error = _notify(
        notifier,
        Notification(
            event=NotifyEvent.NEEDS_MAPPING,
            text=needs_mapping_message(
                po=extraction.customer_po_text,
                unresolved=result.unresolved,
                issues=issue_strs,
            ),
        ),
    )
    return FulfillResult(
        submitted=False,
        order_id=None,
        reason="held_for_mapping",
        unresolved=result.unresolved,
        issues=issue_strs,
        notify_error=notify_error,
    )


def fulfill_resolved(
    order: dict,
    resolution: dict,
    products: dict,
    sink: OrderSink,
    notifier: Notifier,
    amends: str | None = None,
    context: dict | None = None,
) -> FulfillResult:
    """Submit an approved order as the reviewer saw it resolved.

    `context` carries what an export needs and the order itself does not
    say: org_id, item_id, order_date, created_by.

    The SKUs and the customer come from the item's stored resolution against
    the org's master -- a reviewer's pick included -- so nothing is resolved
    again here and nothing can be held: approve already required every line
    to have a SKU and a quantity.
    """
    from order_desk.fulfillment.erp import ErpLine, ErpOrder

    lines = []
    for line, resolved in zip(order["line_items"], resolution["lines"], strict=True):
        product = products[resolved["sku"]]
        lines.append(
            ErpLine(
                sku=product.sku,
                product_name=product.name,
                quantity=line["quantity"],
                unit=product.unit,
                unit_price_cents=product.price_cents or 0,
            )
        )
    customer = resolution["customer"]
    erp_order = ErpOrder(
        customer_po=order.get("customer_po_text"),
        delivery_address=order.get("delivery_address_text"),
        buyer_name=order.get("buyer_name_text"),
        lines=lines,
        amends=amends,
        customer_code=customer["code"],
        customer_name=customer["name"],
        notes="; ".join(
            text for text in (order.get("requested_date_text"), order.get("notes")) if text
        )
        or None,
        **(context or {}),
    )
    receipt = sink.submit(erp_order)
    notify_error = _notify(
        notifier,
        Notification(
            event=NotifyEvent.ORDER_SUBMITTED,
            text=order_submitted_message(
                po=erp_order.customer_po,
                order_id=receipt.order_id,
                n_lines=len(lines),
                total_cents=erp_order.total_cents,
            ),
        ),
    )
    return FulfillResult(
        submitted=True, order_id=receipt.order_id, reason="submitted", notify_error=notify_error
    )

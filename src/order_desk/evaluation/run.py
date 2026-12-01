"""Run the evaluation: extract, pair, learn from the earlier orders, score
the later ones.

Two passes. Pass 1 extracts every message with nothing learned, so orders can
be paired with the ERP before any of them teaches anything. The paired orders
are split by date. The learn set then teaches the org's own alias, sender and
example stores, exactly as a reviewer's approvals would. Pass 2 extracts the
test-set messages again, with that knowledge, and only those are scored; they
are never approved and never teach. Pass 1's results for the same orders are
the baseline: what the system does on day one, before the customer's history.
"""

from __future__ import annotations

import time
from collections import Counter
from datetime import date
from email.utils import parseaddr
from pathlib import Path

from order_desk.api.master_import import parse_purchases, teach_purchases
from order_desk.catalog import normalize
from order_desk.evaluation.history import load_history
from order_desk.evaluation.pairing import Extracted, pair_orders
from order_desk.evaluation.report import write_outputs
from order_desk.evaluation.score import score_order, summarise
from order_desk.evaluation.truth import TruthOrder, read_truth
from order_desk.flywheel.corrections import apply_edits
from order_desk.ingest.standardize import message_key
from order_desk.jobs.handlers import live_item_id
from order_desk.jobs.queue import QUEUED
from order_desk.review.priority import ReviewItem, ReviewStatus
from order_desk.review.resolution import approve_blockers, is_own, own_domains, resolve_item

LEARN_SHARE = 0.7
ACTOR = "evaluation"


RETRY_PAUSE = 5.0  # seconds between looks at jobs waiting out a retry delay


def _drain(state, org_id: str) -> None:
    """Run the org's jobs to their end. A job that failed in passing (a
    timeout, a rate limit) is waiting for its retry, not finished: scoring
    it now would count a model hiccup as a wrong order."""
    while True:
        while state.worker.run_once():
            pass
        if not any(j.status == QUEUED for j in state.jobs.list_recent(org_id, limit=100_000)):
            return
        time.sleep(RETRY_PAUSE)


def _extracted(item: ReviewItem, when: date | None) -> Extracted:
    order = apply_edits(item.extraction, item.edits)
    resolution = item.resolution or {"customer": None, "lines": []}
    customer = resolution["customer"] or {}
    lines = tuple(
        (resolved["sku"], line.get("quantity"))
        for line, resolved in zip(order["line_items"], resolution["lines"], strict=True)
    )
    return Extracted(
        item.id,
        order.get("customer_po_text"),
        customer.get("code"),
        customer.get("name"),
        when,
        lines,
    )


def _is_clean(item: ReviewItem) -> bool:
    """Nothing flagged and nothing blocking: the system claims it is right."""
    return item.priority == 0 and not approve_blockers(item)


def _order_row(item: ReviewItem, when: date | None, truth: TruthOrder) -> dict:
    return {
        **score_order(list(_extracted(item, when).lines), list(truth.lines)),
        "clean": _is_clean(item),
    }


def _master_customer(state, org_id: str, name: str):
    wanted = normalize(name)
    for customer in state.master.list_customers(org_id):
        if wanted in (normalize(customer.code), normalize(customer.name)):
            return customer
    return None


def _learn(state, org_id: str, item: ReviewItem, truth: TruthOrder, own: set[str]) -> None:
    """Teach the org's stores from one earlier order, as its approval would."""
    master = state.master
    customer = _master_customer(state, org_id, truth.customer)
    code = customer.code if customer else None
    address = parseaddr(item.sender or "")[1].lower()
    if customer and "@" in address and not is_own(address, own):
        master.learn_sender(org_id, address, code)
    if customer:  # what was keyed in is what this customer orders
        for line in truth.lines:
            master.learn_purchase(org_id, code, line.sku)

    order = apply_edits(item.extraction, item.edits)
    resolved = [line["sku"] for line in item.resolution["lines"]]
    left = Counter((line.sku, line.quantity) for line in truth.lines)
    open_lines = []
    for i, line in enumerate(order["line_items"]):
        key = (resolved[i], line.get("quantity"))
        if left[key] > 0:
            left[key] -= 1  # already right: nothing to teach
        else:
            open_lines.append(i)
    picks = {}
    for i in open_lines:
        quantity = order["line_items"][i].get("quantity")
        same = [sku for (sku, qty), n in left.items() if qty == quantity and n > 0]
        rivals = [j for j in open_lines if order["line_items"][j].get("quantity") == quantity]
        if len(same) == 1 and len(rivals) == 1:  # the quantity names the line
            picks[str(i)] = same[0]
            left[(same[0], quantity)] -= 1
            master.learn_alias(
                org_id, order["line_items"][i]["product_text"], same[0], code, "history"
            )

    item.picks = {"customer": code, "lines": picks}
    resolve_item(item, master, own)
    state.review_store.save_resolution(item)
    agrees = score_order(list(_extracted(item, None).lines), list(truth.lines))["fully_correct"]
    if agrees and not approve_blockers(item):
        # an approved order is what the model is shown as an example
        state.review_store.submit_review(item.id, ReviewStatus.APPROVED, {}, org_id=org_id)


def _split(pairs: list, learn_until: date | None) -> tuple[list, list]:
    ordered = sorted(pairs, key=lambda pair: (pair[1].date, pair[1].ref))
    if learn_until is not None:
        learn = [p for p in ordered if p[1].date <= learn_until]
    else:
        learn = ordered[: int(len(ordered) * LEARN_SHARE)]
    return learn, ordered[len(learn) :]


def _saving(inputs: dict | None) -> dict | None:
    """Hours and dollars a month, from the founder's own numbers -- stated as
    inputs, never measured here."""
    if not inputs:
        return None
    minutes = inputs["manual_minutes"] - inputs["review_minutes"]
    hours = inputs["orders_per_month"] * minutes / 60
    return {
        "inputs": inputs,
        "hours_per_month": hours,
        "dollars_per_month": hours * inputs["hourly_rate"],
    }


def run_evaluation(
    state,
    org_id: str,
    history_paths: list[Path],
    truth_rows: list[list[str]],
    out_dir: Path,
    *,
    truth_mapping: dict[str, str] | None = None,
    learn_until: date | None = None,
    baseline: bool = False,
    saving_inputs: dict | None = None,
    purchase_rows: list[list[str]] | None = None,
) -> dict:
    """`purchase_rows` is an older sales export: what each customer bought
    before the evaluated period, taught with the learn set and never scored."""
    messages, skipped = load_history(history_paths)
    truth, rejected = read_truth(truth_rows, truth_mapping)
    queue, store = state.jobs, state.review_store
    own = own_domains(state, org_id)
    calls_before = getattr(getattr(state.live_extractor, "_client", None), "calls", 0)

    # pass 1: everything, with nothing learned
    dates: dict[str, date | None] = {}
    names: dict[str, str] = {}
    for message in messages:
        job = queue.enqueue_email(org_id, message_key(message.raw), "history", message.raw, ACTOR)
        if job is not None:
            dates[job.payload["inbound_id"]] = message.date
            names[job.payload["inbound_id"]] = message.name
    _drain(state, org_id)
    items = {it.inbound_id: it for it in store.list_items(org_id) if it.inbound_id in dates}
    orders = {i: it for i, it in items.items() if it.extraction is not None}
    extracted = [_extracted(it, dates[i]) for i, it in orders.items()]
    by_item = {it.id: i for i, it in orders.items()}

    pairs, lone_messages, lone_truth = pair_orders(extracted, truth)
    learn, test = _split(pairs, learn_until)
    before = {t.ref: _order_row(orders[by_item[e.item_id]], e.date, t) for e, t in test}

    for e, t in learn:
        _learn(state, org_id, orders[by_item[e.item_id]], t, own)
    older_lines = 0
    if purchase_rows:
        older_lines, _ = teach_purchases(state.master, org_id, parse_purchases(purchase_rows)[0])

    # pass 2: the test set again, now that the history has been learned
    rows, lines = [], []
    redo = {}
    for e, t in test:
        inbound_id = by_item[e.item_id]
        store.delete_item(e.item_id)
        job = queue.enqueue(org_id, "extract_email", {"inbound_id": inbound_id, "actor": ACTOR})
        redo[t.ref] = (live_item_id(job.id), inbound_id)
    _drain(state, org_id)

    def record(kind: str, item: ReviewItem, when: date | None, t: TruthOrder) -> dict:
        row = _order_row(item, when, t)
        predicted = Counter(pair for pair in _extracted(item, when).lines if pair[0])
        for line in t.lines:
            right = predicted[(line.sku, line.quantity)] > 0
            predicted[(line.sku, line.quantity)] -= right
            lines.append([kind, t.ref, "erp", line.sku, line.quantity, "yes" if right else "no"])
        for (sku, quantity), n in predicted.items():
            lines.extend([[kind, t.ref, "extracted", sku, quantity, "no"]] * max(n, 0))
        return {"set": kind, "item_id": item.id, "erp_ref": t.ref, "customer": t.customer,
                "date": t.date.isoformat(), **row}  # fmt: skip

    for e, t in learn:
        rows.append(record("learn", store.get_item(e.item_id), e.date, t))
    for _e, t in test:
        item_id, inbound_id = redo[t.ref]
        item = store.get_item(item_id)
        if item is None:  # the re-extraction failed: counted, and scored as nothing right
            item = ReviewItem(item_id, "", "", None, [], [], [], 10.0, org_id=org_id)
        row = record("test", item, dates[inbound_id], t)
        row["baseline_lines_right"] = before[t.ref]["lines_right"]
        rows.append(row)

    test_rows = [r for r in rows if r["set"] == "test"]
    unpaired = [
        {"side": "message", "ref": names[by_item[e.item_id]], "reason": "no ERP order matched"}
        for e in lone_messages
    ]
    unpaired += [{"side": "erp", "ref": t.ref, "reason": "no message matched"} for t in lone_truth]
    unpaired += [
        {"side": "message", "ref": names[i], "reason": "not an order, or extraction failed"}
        for i in dates
        if i not in orders
    ]
    result = {
        "org": org_id,
        "counts": {
            "messages": len(dates),
            "skipped_files": len(skipped),
            "erp_orders": len(truth),
            "erp_rows_rejected": len(rejected),
            "paired": len(pairs),
            "learn": len(learn),
            "test": len(test),
            "unpaired_messages": len(lone_messages),
            "unpaired_erp": len(lone_truth),
            "older_sales_lines": older_lines,
        },
        "parameters": {
            "learn_share": LEARN_SHARE if learn_until is None else None,
            "learn_until": learn_until.isoformat() if learn_until else None,
            "model": getattr(state.settings, "extraction_model", None),
        },
        "scores": summarise(test_rows),
        "baseline": summarise(list(before.values())) if baseline else None,
        "saving": _saving(saving_inputs),
        "model_calls": getattr(getattr(state.live_extractor, "_client", None), "calls", 0)
        - calls_before,
    }
    write_outputs(out_dir, result, rows, lines, unpaired, skipped, rejected)
    return result


def purge_org(state, org_id: str) -> None:
    """Remove everything an engagement left: the org's items, stored messages,
    jobs, products, customers and aliases."""
    for item in state.review_store.list_items(org_id):
        state.review_store.delete_item(item.id)
    state.jobs.purge(org_id)
    state.master.purge(org_id)

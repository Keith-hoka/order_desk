"""Pair each extracted order with the ERP order it became.

By the customer's PO reference when both sides carry one. Otherwise by the
same customer, dates within three days and the lines they share -- and only
when one candidate is clearly the best for both sides. A pairing that could
go two ways is left unpaired: a guessed answer key would make every score
built on it meaningless.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date

from order_desk.catalog import normalize
from order_desk.evaluation.truth import TruthOrder

MAX_DAYS_APART = 3


@dataclass(frozen=True)
class Extracted:
    item_id: str
    po: str | None
    customer_code: str | None
    customer_name: str | None
    date: date | None
    lines: tuple[tuple[str | None, int | None], ...]  # (sku, quantity)


def _po(text: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def _same_customer(extracted: Extracted, truth: TruthOrder) -> bool:
    """An order whose customer was not recognised can still be the ERP's: who
    it is from is one of the things the history is there to teach."""
    known = {normalize(extracted.customer_code or ""), normalize(extracted.customer_name or "")}
    known.discard("")
    return not known or normalize(truth.customer) in known


def _overlap(extracted: Extracted, truth: TruthOrder) -> float:
    """How much of the longer order the two share: a line with the same SKU
    and quantity counts fully, the same SKU alone counts half."""
    ours = Counter((sku, qty) for sku, qty in extracted.lines if sku)
    theirs = Counter((line.sku, line.quantity) for line in truth.lines)
    exact = sum((ours & theirs).values())
    our_skus = Counter(sku for sku, _ in extracted.lines if sku)
    their_skus = Counter(line.sku for line in truth.lines)
    by_sku = sum((our_skus & their_skus).values())
    return (exact + 0.5 * (by_sku - exact)) / max(len(extracted.lines), len(truth.lines), 1)


def _unique(keys: list[str]) -> set[str]:
    return {key for key, count in Counter(keys).items() if key and count == 1}


def pair_orders(
    extracted: list[Extracted], truth: list[TruthOrder]
) -> tuple[list[tuple[Extracted, TruthOrder]], list[Extracted], list[TruthOrder]]:
    pairs: list[tuple[Extracted, TruthOrder]] = []
    by_po = {_po(t.po): t for t in truth}
    shared = _unique([_po(e.po) for e in extracted]) & _unique([_po(t.po) for t in truth])
    for e in extracted:
        if _po(e.po) in shared:
            pairs.append((e, by_po[_po(e.po)]))
    taken_e = {e.item_id for e, _ in pairs}
    taken_t = {t.ref for _, t in pairs}

    scores = {}
    for e in extracted:
        for t in truth:
            if e.item_id in taken_e or t.ref in taken_t or e.date is None:
                continue
            if _po(e.po) and _po(t.po):
                continue  # two different PO references are two different orders
            near = abs((e.date - t.date).days) <= MAX_DAYS_APART
            score = _overlap(e, t) if near and _same_customer(e, t) else 0.0
            if score > 0:
                scores[(e.item_id, t.ref)] = score
    by_id = {e.item_id: e for e in extracted}
    by_ref = {t.ref: t for t in truth}
    for (item_id, ref), score in scores.items():
        rivals = [s for (i, r), s in scores.items() if (i == item_id) != (r == ref)]
        if all(score > rival for rival in rivals):
            pairs.append((by_id[item_id], by_ref[ref]))
    paired_e = {e.item_id for e, _ in pairs}
    paired_t = {t.ref for _, t in pairs}
    return (
        pairs,
        [e for e in extracted if e.item_id not in paired_e],
        [t for t in truth if t.ref not in paired_t],
    )

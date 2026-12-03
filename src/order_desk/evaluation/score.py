"""Score extracted orders against the ERP's.

The headline is the share of ERP order lines reproduced with the right SKU
and the right quantity before anyone reviewed them. A wrong line counts as
wrong even when the system flagged it: the flag is measured separately, as
how often a wrong order was flagged and how often a clean one was right.
A line the system left for a person counts against the headline too, so two
more figures say which kind of miss it was: of the lines the system filled a
product in for, how many were right; and how many lines it left open.
"""

from __future__ import annotations

import random
from collections import Counter

from order_desk.evaluation.truth import TruthLine
from order_desk.harness import _ci

BOOTSTRAP_ITERATIONS = 2000
BOOTSTRAP_SEED = 20261201


def score_order(predicted: list[tuple[str | None, int | None]], truth: list[TruthLine]) -> dict:
    """Counts for one order. Lines are matched as multisets: order within an
    order does not matter, a duplicated line must be duplicated."""
    ours = Counter((sku, qty) for sku, qty in predicted if sku)
    theirs = Counter((line.sku, line.quantity) for line in truth)
    our_skus = Counter(sku for sku, _ in predicted if sku)
    their_skus = Counter(line.sku for line in truth)
    lines_right = sum((ours & theirs).values())
    return {
        "erp_lines": len(truth),
        "extracted_lines": len(predicted),
        "filled_lines": sum(1 for sku, _ in predicted if sku),
        "lines_right": lines_right,
        "skus_right": sum((our_skus & their_skus).values()),
        "fully_correct": lines_right == len(truth) == len(predicted),
    }


def _share(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


METRICS = {
    # name: (numerator, denominator) over a list of order rows
    "lines_right_share": lambda r: (
        sum(x["lines_right"] for x in r),
        sum(x["erp_lines"] for x in r),
    ),
    "orders_fully_correct_share": lambda r: (sum(x["fully_correct"] for x in r), len(r)),
    "line_precision": lambda r: (
        sum(x["lines_right"] for x in r),
        sum(x["extracted_lines"] for x in r),
    ),
    "filled_right_share": lambda r: (
        sum(x["lines_right"] for x in r),
        sum(x["filled_lines"] for x in r),
    ),
    "left_share": lambda r: (
        sum(x["extracted_lines"] - x["filled_lines"] for x in r),
        sum(x["extracted_lines"] for x in r),
    ),
    "sku_accuracy": lambda r: (sum(x["skus_right"] for x in r), sum(x["erp_lines"] for x in r)),
    "quantity_accuracy": lambda r: (
        sum(x["lines_right"] for x in r),
        sum(x["skus_right"] for x in r),
    ),
    "clean_orders_correct_share": lambda r: (
        sum(x["fully_correct"] for x in r if x["clean"]),
        sum(1 for x in r if x["clean"]),
    ),
    "wrong_orders_flagged_share": lambda r: (
        sum(1 for x in r if not x["fully_correct"] and not x["clean"]),
        sum(1 for x in r if not x["fully_correct"]),
    ),
}


def summarise(rows: list[dict]) -> dict:
    """Every figure of the report, each with a 95% interval from resampling
    the orders. The same rows always give the same numbers."""
    summary: dict = {"orders": len(rows)}
    rng = random.Random(BOOTSTRAP_SEED)
    samples = [
        [rows[rng.randrange(len(rows))] for _ in rows] for _ in range(BOOTSTRAP_ITERATIONS)
    ] if rows else []  # fmt: skip
    for name, counts in METRICS.items():
        value = _share(*counts(rows))
        drawn = [_share(*counts(sample)) for sample in samples]
        drawn = [d for d in drawn if d is not None]
        summary[name] = {"value": value, "ci": _ci(drawn) if value is not None else None}
    return summary

"""Prove it on your orders: truth in, pairing, scoring."""

from datetime import date

from order_desk.evaluation.pairing import Extracted, pair_orders
from order_desk.evaluation.score import score_order, summarise
from order_desk.evaluation.truth import TruthLine, TruthOrder, read_truth

EXPORT = [
    ["Order No", "Customer PO", "Customer", "Order Date", "Item Code", "Qty"],
    ["SO-1", "PO-77", "Acme Electrical", "03/11/2026", "BRK-20", "12"],
    ["SO-1", "PO-77", "Acme Electrical", "03/11/2026", "CAB-25", "3"],
    ["SO-2", "", "Harbour Sparks", "2026-11-05", "LED-12", "15"],
    ["", "", "No Ref", "2026-11-05", "LED-12", "1"],
    ["SO-3", "", "Acme Electrical", "not a date", "LED-12", "1"],
    ["SO-4", "", "Acme Electrical", "2026-11-06", "LED-12", "two"],
]


def test_export_rows_become_orders() -> None:
    orders, rejected = read_truth(EXPORT)

    assert orders == [
        TruthOrder(
            "SO-1",
            "PO-77",
            "Acme Electrical",
            date(2026, 11, 3),
            (TruthLine("BRK-20", 12), TruthLine("CAB-25", 3)),
        ),
        TruthOrder("SO-2", None, "Harbour Sparks", date(2026, 11, 5), (TruthLine("LED-12", 15),)),
    ]
    assert [(r["row"], r["reason"]) for r in rejected] == [
        (5, "no order reference"),
        (6, "Order Date is not a date: not a date (order SO-3 left out)"),
        (7, "Qty is not a whole number: two (order SO-4 left out)"),
    ]


def test_an_order_with_an_unusable_row_is_left_out_whole() -> None:
    """Half an order is a wrong answer key: a correct reading would score wrong."""
    rows = EXPORT[:1] + [
        ["SO-9", "", "Acme Electrical", "2026-11-06", "LED-12", "4"],
        ["SO-9", "", "Acme Electrical", "2026-11-06", "CAB-25", "2.5"],
    ]

    orders, rejected = read_truth(rows)

    assert orders == []
    assert [r["row"] for r in rejected] == [3]
    assert "SO-9" in rejected[0]["reason"]


def test_a_mapping_overrides_the_header_match() -> None:
    rows = [["Ref", "Who", "When", "Part", "N"], ["A1", "Acme", "2026-11-03", "X-1", "2"]]
    mapping = {"ref": "Ref", "customer": "Who", "date": "When", "sku": "Part", "quantity": "N"}

    orders, rejected = read_truth(rows, mapping)

    assert (orders[0].ref, orders[0].lines, rejected) == ("A1", (TruthLine("X-1", 2),), [])


def test_a_missing_column_is_named() -> None:
    orders, rejected = read_truth([["foo", "bar"], ["1", "2"]])

    assert orders == []
    assert "order reference" in rejected[0]["reason"]


def ext(item_id, lines, po=None, customer="C001", day=3):
    return Extracted(item_id, po, customer, "Acme Electrical", date(2026, 11, day), tuple(lines))


def truth(ref, lines, po=None, customer="Acme Electrical", day=3):
    return TruthOrder(ref, po, customer, date(2026, 11, day), tuple(TruthLine(*x) for x in lines))


def test_orders_pair_by_po_reference_first() -> None:
    e = [ext("E1", [("BRK-20", 12)], po="po 77"), ext("E2", [("LED-12", 1)], po="PO-99")]
    t = [truth("SO-1", [("BRK-20", 12)], po="PO-77"), truth("SO-9", [("LED-12", 1)], po="PO-100")]

    pairs, lone_e, lone_t = pair_orders(e, t)

    assert [(p[0].item_id, p[1].ref) for p in pairs] == [("E1", "SO-1")]
    assert ([x.item_id for x in lone_e], [x.ref for x in lone_t]) == (["E2"], ["SO-9"])


def test_without_a_po_orders_pair_by_customer_date_and_lines() -> None:
    e = [ext("E1", [("BRK-20", 12), ("CAB-25", 3)], day=4)]
    t = [
        truth("SO-1", [("BRK-20", 12), ("CAB-25", 3)], day=3),
        truth("SO-2", [("LED-12", 5)], day=4),
        truth("SO-3", [("BRK-20", 12)], day=20),
        truth("SO-4", [("BRK-20", 12), ("CAB-25", 3)], customer="Harbour Sparks", day=4),
    ]

    pairs, _, lone_t = pair_orders(e, t)

    assert [(p[0].item_id, p[1].ref) for p in pairs] == [("E1", "SO-1")]
    assert [x.ref for x in lone_t] == ["SO-2", "SO-3", "SO-4"]


def test_an_ambiguous_pairing_is_left_unpaired() -> None:
    """Two ERP orders that fit equally well: guessing one would put a wrong
    answer key under the score."""
    e = [ext("E1", [("BRK-20", 12)])]
    t = [truth("SO-1", [("BRK-20", 12)]), truth("SO-2", [("BRK-20", 12)], day=4)]

    pairs, lone_e, lone_t = pair_orders(e, t)

    assert (pairs, len(lone_e), len(lone_t)) == ([], 1, 2)


def test_no_shared_line_is_no_pair() -> None:
    pairs, _, _ = pair_orders([ext("E1", [("LED-12", 1)])], [truth("SO-1", [("BRK-20", 12)])])

    assert pairs == []


def test_an_order_is_scored_line_by_line() -> None:
    row = score_order(
        [("BRK-20", 12), ("CAB-25", 5), (None, 1)],
        [TruthLine("BRK-20", 12), TruthLine("CAB-25", 3), TruthLine("LED-12", 15)],
    )

    assert row == {
        "erp_lines": 3,
        "extracted_lines": 3,
        "filled_lines": 2,
        "lines_right": 1,
        "skus_right": 2,
        "fully_correct": False,
    }


def test_a_perfect_order_is_fully_correct_whatever_the_line_order() -> None:
    row = score_order(
        [("CAB-25", 3), ("BRK-20", 12)], [TruthLine("BRK-20", 12), TruthLine("CAB-25", 3)]
    )

    assert (row["lines_right"], row["fully_correct"]) == (2, True)


def test_the_summary_is_recomputable_from_the_order_rows() -> None:
    rows = [
        {"erp_lines": 2, "extracted_lines": 2, "filled_lines": 2, "lines_right": 2,
         "skus_right": 2, "fully_correct": True, "clean": True},
        {"erp_lines": 3, "extracted_lines": 2, "filled_lines": 2, "lines_right": 1,
         "skus_right": 2, "fully_correct": False, "clean": False},
        {"erp_lines": 1, "extracted_lines": 1, "filled_lines": 0, "lines_right": 0,
         "skus_right": 0, "fully_correct": False, "clean": True},
    ]  # fmt: skip

    s = summarise(rows)

    assert s["orders"] == 3
    assert s["lines_right_share"]["value"] == 3 / 6  # the headline
    assert s["orders_fully_correct_share"]["value"] == 1 / 3
    assert s["line_precision"]["value"] == 3 / 5
    assert s["filled_right_share"]["value"] == 3 / 4  # of what the system filled in
    assert s["left_share"]["value"] == 1 / 5  # left for a person to pick
    assert s["sku_accuracy"]["value"] == 4 / 6
    assert s["quantity_accuracy"]["value"] == 3 / 4
    assert s["clean_orders_correct_share"]["value"] == 1 / 2
    assert s["wrong_orders_flagged_share"]["value"] == 1 / 2
    low, high = s["lines_right_share"]["ci"]
    assert 0 <= low <= 0.5 <= high <= 1
    assert summarise(rows) == s  # a fixed seed: the same rows give the same report


def test_an_empty_test_set_has_no_figures() -> None:
    s = summarise([])

    assert s["orders"] == 0
    assert s["lines_right_share"] == {"value": None, "ci": None}


def test_an_order_with_no_product_matched_still_pairs_by_its_quantities() -> None:
    """Pairing must not depend on what is being measured: an order the system
    could not match a single product on is the one most worth scoring."""
    e = [ext("E1", [(None, 12), (None, 3)], day=4)]
    t = [
        truth("SO-1", [("BRK-20", 12), ("CAB-25", 3)], day=3),
        truth("SO-2", [("LED-12", 5)], day=4),
    ]

    pairs, lone_e, _ = pair_orders(e, t)

    assert [(p[0].item_id, p[1].ref) for p in pairs] == [("E1", "SO-1")]
    assert lone_e == []


def test_one_quantity_in_common_out_of_four_lines_is_not_the_same_order() -> None:
    e = [ext("E1", [(None, 12), (None, 3), (None, 7), (None, 9)])]
    t = [truth("SO-1", [("BRK-20", 12), ("CAB-25", 50), ("LED-12", 60), ("TAPE", 70)])]

    assert pair_orders(e, t)[0] == []


def test_a_po_reference_is_the_same_with_or_without_its_prefix() -> None:
    e = [ext("E1", [("BRK-20", 12)], po="4471")]
    t = [truth("SO-1", [("LED-12", 1)], po="PO 4471", day=9)]

    pairs, _, _ = pair_orders(e, t)

    assert [(p[0].item_id, p[1].ref) for p in pairs] == [("E1", "SO-1")]


def test_the_same_po_number_from_another_customer_is_another_order() -> None:
    e = [ext("E1", [("BRK-20", 12)], po="1001")]
    t = [truth("SO-1", [("LED-12", 1)], po="1001", customer="Harbour Sparks")]

    assert pair_orders(e, t)[0] == []


def test_an_order_already_paired_no_longer_competes_for_another() -> None:
    """A customer who orders the same product every day: yesterday's order,
    once paired, must not stand between today's order and its own."""
    e = [ext("E1", [("BRK-20", 5)]), ext("E2", [(None, 8)], day=4)]
    t = [truth("SO-1", [("BRK-20", 5)]), truth("SO-2", [("BRK-20", 8)], day=4)]

    pairs, lone_e, lone_t = pair_orders(e, t)

    assert sorted((p[0].item_id, p[1].ref) for p in pairs) == [("E1", "SO-1"), ("E2", "SO-2")]
    assert (lone_e, lone_t) == ([], [])


def test_a_po_every_order_carries_does_not_keep_them_from_pairing() -> None:
    """ "STOCK" on every order names none of them: they pair by their lines."""
    e = [ext("E1", [("BRK-20", 5)], po="STOCK"), ext("E2", [("LED-12", 8)], po="STOCK", day=4)]
    t = [
        truth("SO-1", [("BRK-20", 5)], po="STOCK"),
        truth("SO-2", [("LED-12", 8)], po="STOCK", day=4),
    ]

    pairs, _, _ = pair_orders(e, t)

    assert sorted((p[0].item_id, p[1].ref) for p in pairs) == [("E1", "SO-1"), ("E2", "SO-2")]

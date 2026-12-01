"""The matcher on the electrical demo's own wordings: every order line as its
customer wrote it, resolved on day one with nothing learned. No model runs
here; the wordings come from the demo generator."""

import importlib.util
import random

from order_desk.api.master import MasterProduct
from order_desk.fulfillment.master_resolve import resolve_line


def demo_lines() -> tuple[list[MasterProduct], list[dict]]:
    spec = importlib.util.spec_from_file_location("demo", "scripts/build_demo_electrical.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    catalogue = demo.products()
    orders = demo.make_orders(random.Random(demo.SEED), catalogue)
    products = [MasterProduct(p["Item Code"], p["Description"], p["UOM"]) for p in catalogue]
    return products, [line for order in orders for line in order["lines"]]


def test_the_matcher_never_fills_in_a_wrong_product_on_the_demo() -> None:
    products, lines = demo_lines()

    resolved = [(resolve_line(line["wording"], products, [], None).sku, line) for line in lines]
    wrong = [(line["wording"], sku) for sku, line in resolved if sku not in (None, line["sku"])]
    right = sum(1 for sku, line in resolved if sku == line["sku"])

    assert wrong == []
    assert len(lines) == 123
    assert right >= 105  # the rest name a product family without saying which variant

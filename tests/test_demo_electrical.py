"""The committed electrical-wholesaler demo: consistent, small, all invented."""

import csv
import json
from pathlib import Path

from order_desk.ingest.attachments import documents_of

DEMO = Path("data/demo_electrical")


def _rows(name: str) -> list[dict]:
    with (DEMO / name).open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_product_codes_are_unique() -> None:
    codes = [row["Item Code"] for row in _rows("products.csv")]

    assert len(codes) == len(set(codes)) > 200


def test_the_erp_export_refers_only_to_real_products_and_customers() -> None:
    skus = {row["Item Code"] for row in _rows("products.csv")}
    customers = {row["Company Name"] for row in _rows("customers.csv")}
    truth = _rows("erp_export.csv")

    assert {row["Item Code"] for row in truth} <= skus
    assert {row["Customer"] for row in truth} <= customers
    assert len({row["Order No"] for row in truth}) == 36


def test_every_order_format_is_present_and_readable() -> None:
    manifest = json.loads((DEMO / "MANIFEST.json").read_text(encoding="utf-8"))
    files = sorted((DEMO / "orders").glob("*.eml"))

    assert len(files) == manifest["orders"] == 36
    assert set(manifest["formats"]) == {
        "body",
        "chat_zh",
        "mixed_zh",
        "pdf",
        "photo",
        "scan",
        "xlsx",
    }
    for path in files:
        documents = documents_of(path.read_bytes())
        assert all(doc.status == "read" for doc in documents), path.name
        if path.stem.split("-", 1)[1] not in ("body", "mixed_zh"):
            assert len(documents) == 1, path.name


def test_the_demo_stays_small_and_says_it_is_a_demo() -> None:
    total = sum(path.stat().st_size for path in DEMO.rglob("*") if path.is_file())

    assert total < 5 * 1024 * 1024
    assert all(".test" in row["Domain"] for row in _rows("customers.csv"))

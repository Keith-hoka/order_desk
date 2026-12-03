"""The evaluation end to end, with a scripted stand-in for the model."""

import csv
import json
import mailbox
import re
from datetime import date
from email.message import EmailMessage

import pytest
from builders import SECRET
from store_backend import install_stores
from test_attachments import pdf_bytes

from order_desk.api.app import create_app
from order_desk.api.config import Settings
from order_desk.api.live_extract import ApiLiveExtractor
from order_desk.api.master import MasterCustomer, MasterProduct
from order_desk.evaluation.history import load_history
from order_desk.evaluation.run import purge_org, run_evaluation
from order_desk.extract_api.client import ApiEnvelope
from order_desk.review.priority import ReviewStatus

ORG = "org-prospect"


class ScriptedApi:
    """Reads lines like "12 x 20A breaker" out of the body, as a model would."""

    def __init__(self) -> None:
        self.calls = 0
        self.examples_seen: list[int] = []

    def extract(self, subject, body, documents, examples):
        self.calls += 1
        self.examples_seen.append(len(examples))
        lines = [
            {
                "product_text": m.group(2).strip(),
                "quantity": int(m.group(1)),
                "unit_text": None,
                "unit_price_text": None,
                "item_notes": None,
            }
            for m in re.finditer(r"^(\d+) x (.+)$", body, re.MULTILINE)
        ]
        order = {
            "customer_po_text": None,
            "requested_date_text": None,
            "delivery_address_text": None,
            "buyer_name_text": None,
            "notes": None,
            "line_items": lines,
        }
        return ApiEnvelope.model_validate(
            {
                "email_class": "new_order" if lines else "other",
                "order": order if lines else None,
                "unsure_fields": [],
                "order_count": 1 if lines else 0,
                "order_source": "body",
                "customer_name_text": None,
            }
        )


def eml(day: int, body: str, sender="buyer@acme.test") -> bytes:
    msg = EmailMessage()
    msg["Subject"] = f"order {day}"
    msg["From"] = sender
    msg["Date"] = f"{day:02d} Nov 2026 09:00:00 +1100"
    msg["Message-ID"] = f"<o{day}@acme.test>"
    msg.set_content(body)
    return msg.as_bytes()


@pytest.fixture
def state():
    settings = Settings(adapter_model="x", vllm_base_url="", vllm_api_key="", jwt_secret=SECRET)
    app = create_app(settings)
    install_stores(app, [])
    app.state.live_extractor = ApiLiveExtractor(ScriptedApi())
    app.state.master.upsert_products(
        ORG,
        [
            MasterProduct("BRK-20", "20A single pole breaker", "pcs"),
            MasterProduct("LED-12", "LED batten 1200mm 40W", "each"),
        ],
    )
    app.state.master.upsert_customers(ORG, [MasterCustomer("C001", "Acme Electrical")])
    return app.state


@pytest.fixture
def history(tmp_path):
    """Ten days of orders. The customer calls BRK-20 "the usual breakers",
    which no product name resembles: only history can teach it."""
    folder = tmp_path / "history"
    folder.mkdir()
    for day in range(1, 11):
        body = f"{day + 10} x the usual breakers\n{day} x LED batten 1200mm 40W\n"
        (folder / f"order-{day:02d}.eml").write_bytes(eml(day, body))
    (folder / "newsletter.eml").write_bytes(eml(11, "no order here"))
    (folder / "notes.docx").write_bytes(b"PK\x03\x04 not readable")
    return folder


@pytest.fixture
def truth_rows():
    rows = [["Order No", "Customer", "Order Date", "Item Code", "Qty"]]
    for day in range(1, 11):
        rows.append([f"SO-{day}", "Acme Electrical", f"2026-11-{day:02d}", "BRK-20", str(day + 10)])
        rows.append([f"SO-{day}", "Acme Electrical", f"2026-11-{day:02d}", "LED-12", str(day)])
    rows += [["SO-99", "Acme Electrical", "2026-11-25", "LED-12", "500"]]
    return rows


def test_history_is_loaded_from_files_of_every_kind(tmp_path, history) -> None:
    box = mailbox.mbox(tmp_path / "old.mbox")
    box.add(mailbox.mboxMessage(eml(20, "3 x LED batten 1200mm 40W\n")))
    box.flush()
    (history / "po.pdf").write_bytes(pdf_bytes())

    messages, skipped = load_history([history, tmp_path / "old.mbox"])

    assert len(messages) == 13  # 11 emails, 1 loose PDF as a message, 1 from the mbox
    loose = next(m for m in messages if m.name == "po.pdf")
    assert b"po.pdf" in loose.raw and loose.date is not None
    assert skipped == [{"file": "notes.docx", "reason": "not an email or a readable document"}]


def test_history_teaches_and_only_the_later_orders_are_scored(state, history, truth_rows, tmp_path):
    out = tmp_path / "out"

    result = run_evaluation(state, ORG, [history], truth_rows, out, baseline=True)

    counts = result["counts"]
    assert (counts["messages"], counts["paired"], counts["learn"], counts["test"]) == (11, 10, 7, 3)
    assert counts["unpaired_erp"] == 1 and counts["skipped_files"] == 1
    # before learning "the usual breakers" resolves to nothing: half the lines
    assert result["baseline"]["lines_right_share"]["value"] == 0.5
    assert result["scores"]["lines_right_share"]["value"] == 1.0
    assert result["scores"]["orders_fully_correct_share"]["value"] == 1.0
    assert result["model_calls"] == 11 + 3


def test_a_passing_model_failure_is_retried_not_scored_as_wrong(
    state, history, truth_rows, tmp_path, monkeypatch
) -> None:
    from datetime import timedelta

    import order_desk.evaluation.run as run
    import order_desk.jobs.queue as queue

    monkeypatch.setattr(queue, "backoff", lambda attempts: timedelta(milliseconds=20))
    monkeypatch.setattr(run, "RETRY_PAUSE", 0.03)
    api = state.live_extractor._client
    real, failed = api.extract, []

    def flaky(subject, body, documents, examples):
        if len(failed) < 2 and api.calls in (2, 12):
            failed.append(api.calls)
            api.calls += 1
            raise TimeoutError("rate limited")
        return real(subject, body, documents, examples)

    api.extract = flaky

    result = run_evaluation(state, ORG, [history], truth_rows, tmp_path / "out", baseline=True)

    assert len(failed) == 2
    assert result["counts"]["paired"] == 10
    assert result["scores"]["lines_right_share"]["value"] == 1.0


def test_no_test_order_is_ever_learned_from(state, history, truth_rows, tmp_path) -> None:
    run_evaluation(state, ORG, [history], truth_rows, tmp_path / "out")

    items = state.review_store.list_items(ORG)
    approved = [it for it in items if it.status == ReviewStatus.APPROVED]
    test_days = {"order 8", "order 9", "order 10"}
    assert len(approved) == 7
    assert not {it.subject for it in approved} & test_days
    aliases = state.master.aliases(ORG)
    assert [(a.mention, a.sku, a.customer_code) for a in aliases] == [
        ("the usual breakers", "BRK-20", "C001")
    ]
    assert aliases[0].uses == 7  # once per learn-set order, never from the test set
    scripted = state.live_extractor._client
    assert scripted.examples_seen[:11] == [0] * 11  # pass 1 saw no examples
    assert all(n > 0 for n in scripted.examples_seen[11:])  # the re-extraction did


def test_every_figure_traces_to_the_files(state, history, truth_rows, tmp_path) -> None:
    out = tmp_path / "out"
    result = run_evaluation(state, ORG, [history], truth_rows, out, baseline=True)

    orders = list(csv.DictReader((out / "orders.csv").open(encoding="utf-8")))
    lines = list(csv.DictReader((out / "lines.csv").open(encoding="utf-8")))
    unpaired = list(csv.DictReader((out / "unpaired.csv").open(encoding="utf-8")))
    run = json.loads((out / "run.json").read_text(encoding="utf-8"))

    test_rows = [o for o in orders if o["set"] == "test"]
    assert len(orders) == 10 and len(test_rows) == 3
    right = sum(int(o["lines_right"]) for o in test_rows)
    total = sum(int(o["erp_lines"]) for o in test_rows)
    assert right / total == result["scores"]["lines_right_share"]["value"]
    assert sum(1 for line in lines if line["set"] == "test" and line["right"] == "yes") == right
    assert {u["side"] for u in unpaired} == {"erp", "message", "file"}
    assert run["counts"] == result["counts"] and run["model_calls"] == 14
    assert run["parameters"]["learn_share"] == 0.7
    for lang in ("en", "zh-Hans", "zh-Hant"):
        html = (out / f"report.{lang}.html").read_text(encoding="utf-8")
        assert "100%" in html and "50%" in html
    filled = sum(int(o["filled_lines"]) for o in test_rows)
    assert right / filled == result["scores"]["filled_right_share"]["value"] == 1.0
    assert result["scores"]["left_share"]["value"] == 0.0
    english = (out / "report.en.html").read_text(encoding="utf-8")
    assert "filled in" in english and "left for a person" in english


def test_learn_until_sets_the_split_by_date(state, history, truth_rows, tmp_path) -> None:
    from datetime import date

    result = run_evaluation(
        state, ORG, [history], truth_rows, tmp_path / "out", learn_until=date(2026, 11, 4)
    )

    assert (result["counts"]["learn"], result["counts"]["test"]) == (4, 6)


def test_time_and_money_appear_only_when_the_inputs_are_given(
    state, history, truth_rows, tmp_path
) -> None:
    out = tmp_path / "out"
    plain = run_evaluation(state, ORG, [history], truth_rows, out)
    purge_org(state, ORG)
    state.master.upsert_products(ORG, [MasterProduct("BRK-20", "20A single pole breaker")])
    inputs = {"orders_per_month": 600, "manual_minutes": 4, "review_minutes": 1, "hourly_rate": 40}
    saving = run_evaluation(state, ORG, [history], truth_rows, out, saving_inputs=inputs)

    assert plain["saving"] is None
    assert saving["saving"]["hours_per_month"] == 30.0
    assert saving["saving"]["dollars_per_month"] == 1200.0
    assert saving["saving"]["inputs"]["hourly_rate"] == 40


def test_purge_removes_the_engagement(state, history, truth_rows, tmp_path) -> None:
    run_evaluation(state, ORG, [history], truth_rows, tmp_path / "out")

    purge_org(state, ORG)

    assert state.review_store.list_items(ORG) == []
    assert state.master.list_products(ORG) == [] and state.master.aliases(ORG) == []
    assert state.jobs.list_recent(ORG) == []


def test_the_earlier_orders_teach_which_variant_a_customer_means(state, tmp_path) -> None:
    """Later orders leave the colour temperature off. What the same customer
    was keyed in for earlier is the only thing that tells the two apart."""
    state.master.upsert_products(
        ORG,
        [
            MasterProduct("LED-40", "LED batten 600mm 20W 4000K", "each"),
            MasterProduct("LED-60", "LED batten 600mm 20W 6000K", "each"),
        ],
    )
    folder = tmp_path / "history"
    folder.mkdir()
    rows = [["Order No", "Customer", "Order Date", "Item Code", "Qty"]]
    for day in range(1, 11):
        wording = "LED batten 600mm 20W 6000K" if day <= 7 else "LED batten 600mm 20W"
        (folder / f"order-{day:02d}.eml").write_bytes(eml(day, f"{day} x {wording}\n"))
        rows.append([f"SO-{day}", "Acme Electrical", f"2026-11-{day:02d}", "LED-60", str(day)])

    result = run_evaluation(state, ORG, [folder], rows, tmp_path / "out", baseline=True)

    assert result["counts"]["test"] == 3
    assert result["baseline"]["lines_right_share"]["value"] == 0.0
    assert result["scores"]["lines_right_share"]["value"] == 1.0


def test_older_sales_lines_teach_what_the_recent_orders_never_showed(state, tmp_path) -> None:
    """A year of sales lines says which variant this customer buys, though no
    order in the evaluated month spelled it out."""
    state.master.upsert_products(
        ORG,
        [
            MasterProduct("LED-40", "LED batten 600mm 20W 4000K", "each"),
            MasterProduct("LED-60", "LED batten 600mm 20W 6000K", "each"),
        ],
    )
    state.master.upsert_customers(ORG, [MasterCustomer("C001", "Acme Electrical", ("acme.test",))])
    folder = tmp_path / "history"
    folder.mkdir()
    rows = [["Order No", "Customer", "Order Date", "Item Code", "Qty"]]
    for day in range(1, 11):
        (folder / f"order-{day:02d}.eml").write_bytes(eml(day, f"{day} x LED batten 600mm 20W\n"))
        rows.append([f"SO-{day}", "Acme Electrical", f"2026-11-{day:02d}", "LED-60", str(day)])
    older = [["Invoice", "Customer", "Item Code"], ["INV-1", "Acme Electrical", "LED-60"]]

    result = run_evaluation(
        state, ORG, [folder], rows, tmp_path / "out", baseline=True,
        learn_until=date(2026, 10, 31), purchase_rows=older,
    )  # fmt: skip

    assert (result["counts"]["learn"], result["counts"]["test"]) == (0, 10)
    assert result["baseline"]["lines_right_share"]["value"] == 0.0
    assert result["scores"]["lines_right_share"]["value"] == 1.0

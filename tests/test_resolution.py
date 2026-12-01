"""An item's resolution: its customer and each line's SKU, with picks on top."""

import pytest

from order_desk.api.master import InMemoryMasterStore, MasterCustomer, MasterProduct
from order_desk.ingest.standardize import standardize_email
from order_desk.review.priority import FieldFlag, ReviewItem
from order_desk.review.resolution import learn_from_approval, resolve_item


def line(product, qty=5, unit="pcs"):
    return {
        "product_text": product,
        "quantity": qty,
        "unit_text": unit,
        "unit_price_text": None,
        "item_notes": None,
    }


def item(*lines, sender="orders@acme.test", **extra) -> ReviewItem:
    extraction = {
        "customer_po_text": "PO-1",
        "requested_date_text": None,
        "delivery_address_text": None,
        "buyer_name_text": None,
        "notes": None,
        "line_items": list(lines),
    }
    values = {
        "id": "EXC-1",
        "subject": "s",
        "body": "b",
        "extraction": extraction,
        "field_flags": [],
        "asks": [],
        "violations": [],
        "priority": 0.0,
        "org_id": "org-a",
        "sender": sender,
    }
    return ReviewItem(**{**values, **extra})


@pytest.fixture
def master():
    store = InMemoryMasterStore()
    store.upsert_products(
        "org-a",
        [
            MasterProduct("BRK-20", "20A single pole breaker", "pcs", 10, 200, 1250),
            MasterProduct("CAB-25", "2.5mm twin and earth cable 100m", "roll", None, None, None),
        ],
    )
    store.upsert_customers("org-a", [MasterCustomer("C001", "Acme Electrical", ("acme.test",))])
    return store


def codes(it) -> list[tuple[str, str | None]]:
    return [(c["code"], c["path"]) for c in it.checks]


def test_a_clean_order_resolves_with_no_checks(master) -> None:
    it = item(line("20A single pole breaker", 12))

    resolve_item(it, master, set())

    assert it.resolution["customer"] == {
        "code": "C001",
        "name": "Acme Electrical",
        "method": "domain",
    }
    resolved = it.resolution["lines"][0]
    assert (resolved["sku"], resolved["method"]) == ("BRK-20", "name")
    assert resolved["candidates"][0]["sku"] == "BRK-20"
    assert (it.checks, it.priority) == ([], 0.0)


def test_unresolved_and_fuzzy_lines_are_flagged_at_the_line(master) -> None:
    it = item(line("20A single pole breakers", 12), line("junction box IP66", 3))

    resolve_item(it, master, set())

    assert codes(it) == [("sku_fuzzy", "line_items.0"), ("sku_unresolved", "line_items.1")]
    assert it.priority == 14.0


def test_an_unknown_sender_is_an_unresolved_customer(master) -> None:
    it = item(line("20A single pole breaker", 12), sender="someone@nowhere.test")

    resolve_item(it, master, set())

    assert it.resolution["customer"] is None
    assert codes(it) == [("customer_unresolved", None)]


def test_a_pick_wins_and_survives_another_resolution(master) -> None:
    it = item(line("junction box IP66", 12, "rolls"), sender=None)
    it.picks = {"customer": "C001", "lines": {"0": "CAB-25"}}

    resolve_item(it, master, set())
    resolve_item(it, master, set())

    assert it.resolution["customer"]["method"] == "pick"
    assert (it.resolution["lines"][0]["sku"], it.resolution["lines"][0]["method"]) == (
        "CAB-25",
        "pick",
    )
    assert it.checks == []


def test_edits_are_resolved_not_the_models_first_reading(master) -> None:
    it = item(line("junction box IP66", 12))
    it.edits = {"line_items.0.product_text": "20A single pole breaker"}

    resolve_item(it, master, set())

    assert it.resolution["lines"][0]["sku"] == "BRK-20"


def test_quantity_and_unit_problems_flag_but_are_not_blocking(master) -> None:
    it = item(
        line("20A single pole breaker", 2),
        line("20A single pole breaker", 999),
        line("20A single pole breaker", 50, "rolls"),
        line("20A single pole breaker", 50, "each"),
    )

    resolve_item(it, master, set())

    assert codes(it) == [
        ("quantity_below_moq", "line_items.0.quantity"),
        ("quantity_above_max", "line_items.1.quantity"),
        ("unit_mismatch", "line_items.2.unit_text"),
    ]
    assert it.checks[0]["params"] == {"moq": 10}
    assert it.checks[2]["params"] == {"unit": "pcs"}
    assert it.priority == 12.0


def test_other_checks_and_the_adapter_score_are_kept(master) -> None:
    flag = FieldFlag("customer_po_text", 0.9, 0.6, True)
    it = item(line("junction box IP66", 3), field_flags=[flag], asks=["an ask"])
    it.checks = [
        {"code": "model_unsure", "path": "customer_po_text", "params": {}},
        {"code": "sku_unresolved", "path": "line_items.9", "params": {}},  # stale
    ]

    resolve_item(it, master, set())

    assert codes(it) == [("model_unsure", "customer_po_text"), ("sku_unresolved", "line_items.0")]
    assert it.priority == 1.0 + 4.0 + 1.0 + 10.0  # band + ask + unsure + unresolved


def test_an_item_with_no_order_has_no_resolution(master) -> None:
    it = item()
    it.extraction = None

    resolve_item(it, master, set())

    assert (it.resolution, it.checks) == (None, [])


FORWARD = (
    "Subject: Fwd: order\r\nFrom: Sales <sales@wholesaler.test>\r\n\r\n"
    "see below\r\n\r\n---------- Forwarded message ---------\r\n"
    "From: Tony <tony@harbour.test>\r\nDate: Mon, 30 Nov 2026\r\n"
    "Subject: order for Friday\r\nTo: sales@wholesaler.test\r\n\r\n"
    "Hi, please send 40 lengths of 20mm conduit.\r\nTony\r\n"
)


def test_a_forwarded_message_keeps_its_original_sender_and_body() -> None:
    std = standardize_email(FORWARD)

    assert std.forwarded.sender == "Tony <tony@harbour.test>"
    assert std.forwarded.subject == "order for Friday"
    assert "40 lengths of 20mm conduit" in std.forwarded.body
    assert standardize_email("Subject: s\r\n\r\nplain").forwarded is None


OUTLOOK_FORWARD = (
    "Subject: FW: order\r\nFrom: Sales <sales@wholesaler.test>\r\n\r\n"
    "Hi, please enter this one.\r\n\r\n"
    "From: Tony <tony@harbour.test>\r\nSent: Monday, 30 November 2026 9:12 AM\r\n"
    "To: Sales <sales@wholesaler.test>\r\nSubject: order for Friday\r\n\r\n"
    "Please send 40 lengths of 20mm conduit.\r\n"
)
CHINESE_FORWARD = (
    "Subject: order\r\nFrom: sales@wholesaler.test\r\n"
    "Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: 8bit\r\n\r\n"
    "请录入\r\n\r\n"
    "---------- 转发的邮件 ----------\r\n发件人： 王先生 <wang@customer.test>\r\n"
    "日期： 2026年11月30日\r\n主题： 十二月订单\r\n收件人： sales@wholesaler.test\r\n\r\n"
    "请发 20 箱胶带。\r\n"
)


def test_an_outlook_forward_is_recognised() -> None:
    forwarded = standardize_email(OUTLOOK_FORWARD).forwarded

    assert forwarded.sender == "Tony <tony@harbour.test>"
    assert forwarded.subject == "order for Friday"
    assert forwarded.body == "Please send 40 lengths of 20mm conduit."


def test_a_chinese_forward_is_recognised() -> None:
    forwarded = standardize_email(CHINESE_FORWARD.encode()).forwarded

    assert forwarded.sender == "王先生 <wang@customer.test>"
    assert forwarded.subject == "十二月订单"
    assert forwarded.body == "请发 20 箱胶带。"


def test_a_signature_block_with_one_from_line_is_not_a_forward() -> None:
    raw = "Subject: s\r\n\r\nPlease send 5.\r\n\r\nFrom: the warehouse team\r\nThanks\r\n"

    assert standardize_email(raw).forwarded is None


def test_a_quantity_must_be_a_positive_whole_number_to_approve(master) -> None:
    from order_desk.review.resolution import approve_blockers

    it = item(line("20A single pole breaker", 12), line("20A single pole breaker", 12))
    it.edits = {"line_items.0.quantity": "-5", "line_items.1.quantity": "ten"}
    resolve_item(it, master, set())

    assert approve_blockers(it) == ["line_items.0.quantity", "line_items.1.quantity"]


def test_a_pick_for_a_line_that_no_longer_exists_is_dropped(master) -> None:
    it = item(line("junction box IP66", 12), line("mystery", 3))
    it.picks = {"customer": "C001", "lines": {"1": "CAB-25", "7": "BRK-20", "x": "BRK-20"}}
    it.edits = {"line_items.1": "__deleted__"}

    resolve_item(it, master, set())

    assert it.picks["lines"] == {}
    assert len(it.resolution["lines"]) == 1


def test_own_domains_keep_only_the_address_on_a_public_mail_service() -> None:
    from types import SimpleNamespace

    from order_desk.api.org_settings import InMemoryOrgSettings
    from order_desk.api.users import InMemoryUserStore, UserRecord
    from order_desk.review.resolution import is_own, own_domains

    users = InMemoryUserStore()
    users.add(UserRecord("boss@wholesaler.test", "org-a", "admin"), None)
    users.add(UserRecord("clerk.wholesaler@gmail.com", "org-a", "reviewer"), None)
    state = SimpleNamespace(users=users, org_settings=InMemoryOrgSettings())

    own = own_domains(state, "org-a")

    assert own == {"wholesaler.test", "clerk.wholesaler@gmail.com"}
    assert is_own("anyone@wholesaler.test", own) and is_own("clerk.wholesaler@gmail.com", own)
    assert not is_own("customer@gmail.com", own)


LAMPS = [
    MasterProduct("LED-40", "LED batten 600mm 20W 4000K", "each"),
    MasterProduct("LED-60", "LED batten 600mm 20W 6000K", "each"),
]


def test_a_tie_decided_by_what_the_customer_ordered_before_is_flagged(master) -> None:
    master.upsert_products("org-a", LAMPS)
    master.learn_purchase("org-a", "C001", "LED-60")
    it = item(line("LED batten 600mm 20W", 6, "each"))

    resolve_item(it, master, set())

    resolved = it.resolution["lines"][0]
    assert (resolved["sku"], resolved["method"]) == ("LED-60", "history")
    assert codes(it) == [("sku_history", "line_items.0")]
    assert it.priority == 4.0


def test_another_customers_orders_decide_nothing(master) -> None:
    master.upsert_products("org-a", LAMPS)
    master.learn_purchase("org-a", "C999", "LED-60")
    it = item(line("LED batten 600mm 20W", 6, "each"))

    resolve_item(it, master, set())

    assert it.resolution["lines"][0]["sku"] is None


def test_an_approved_order_is_remembered_as_what_the_customer_orders(master) -> None:
    master.upsert_products("org-a", LAMPS)
    it = item(line("20A single pole breaker", 12), line("LED batten 600mm 20W", 6, "each"))
    it.picks = {"lines": {"1": "LED-40"}}
    resolve_item(it, master, set())

    learn_from_approval(it, master, set())

    assert master.bought("org-a", "C001") == {"BRK-20", "LED-40"}

"""One contract for every MasterStore: an org's products, customers, aliases."""

import pytest
from db_backends import fresh_engine, sql_urls

from order_desk.api.master import (
    InMemoryMasterStore,
    MasterCustomer,
    MasterProduct,
    seed_demo_master,
)
from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.db.master import SqlMasterStore

BREAKER = MasterProduct("BRK-20", "20A single pole breaker", "pcs", 1, 500, 1250)
CABLE = MasterProduct("CAB-25", "2.5mm twin and earth 100m", "roll", None, None, None)
ACME = MasterCustomer("C001", "Acme Electrical", ("orders@acme.test", "acme.test"))

STORES = [
    pytest.param(InMemoryMasterStore, id="memory"),
    *[
        pytest.param(lambda url=url: SqlMasterStore(fresh_engine(url)), id=url.split(":")[0])
        for url in sql_urls()
    ],
]


@pytest.fixture(params=STORES)
def store(request):
    return request.param()


def test_products_are_upserted_by_sku(store) -> None:
    store.upsert_products("org-a", [BREAKER, CABLE])
    store.upsert_products("org-a", [MasterProduct("BRK-20", "20A MCB", "each", 2, 100, 999)])

    assert store.get_product("org-a", "BRK-20").name == "20A MCB"
    assert [p.sku for p in store.list_products("org-a")] == ["BRK-20", "CAB-25"]
    assert store.get_product("org-a", "CAB-25") == CABLE
    assert store.get_product("org-a", "NOPE") is None


def test_products_belong_to_their_org(store) -> None:
    store.upsert_products("org-a", [BREAKER])

    assert store.list_products("org-b") == []
    assert store.get_product("org-b", "BRK-20") is None
    assert store.search_products("org-b", "breaker") == []


def test_products_are_searched_by_code_or_name(store) -> None:
    store.upsert_products("org-a", [BREAKER, CABLE])

    assert [p.sku for p in store.search_products("org-a", "brk")] == ["BRK-20"]
    assert [p.sku for p in store.search_products("org-a", "Twin and EARTH")] == ["CAB-25"]
    assert store.search_products("org-a", "nothing like it") == []


def test_products_missing_from_a_new_list_can_be_deactivated(store) -> None:
    store.upsert_products("org-a", [BREAKER, CABLE])

    assert store.deactivate_missing("org-a", {"BRK-20"}) == 1

    assert [p.sku for p in store.list_products("org-a")] == ["BRK-20"]
    assert store.get_product("org-a", "CAB-25").active is False
    assert [p.sku for p in store.search_products("org-a", "twin")] == []


def test_customers_are_upserted_by_code(store) -> None:
    store.upsert_customers("org-a", [ACME])
    store.upsert_customers("org-a", [MasterCustomer("C001", "Acme Electrical Pty Ltd", ())])

    assert store.get_customer("org-a", "C001").name == "Acme Electrical Pty Ltd"
    assert store.list_customers("org-b") == []


def test_a_sender_is_learned_once(store) -> None:
    store.upsert_customers("org-a", [ACME])

    store.learn_sender("org-a", "Buyer@Acme-Mail.test", "C001")
    store.learn_sender("org-a", "buyer@acme-mail.test", "C001")

    senders = store.get_customer("org-a", "C001").senders
    assert senders == ("orders@acme.test", "acme.test", "buyer@acme-mail.test")


def test_an_alias_is_learned_and_the_last_pick_wins(store) -> None:
    store.learn_alias("org-a", "20 amp breaker", "BRK-20", "C001", "review")
    store.learn_alias("org-a", "20 amp breaker", "BRK-32", "C001", "review")
    store.learn_alias("org-a", "20 amp breaker", "BRK-20", None, "history")

    found = {(a.customer_code, a.sku, a.uses) for a in store.aliases("org-a")}
    assert found == {("C001", "BRK-32", 2), (None, "BRK-20", 1)}
    assert store.aliases("org-b") == []


def test_an_alias_can_be_deleted(store) -> None:
    store.learn_alias("org-a", "tape", "TAP-1", None, "review")
    store.learn_alias("org-a", "tape", "TAP-2", "C001", "review")

    store.delete_alias("org-a", "tape", None)

    assert [(a.customer_code, a.sku) for a in store.aliases("org-a")] == [("C001", "TAP-2")]


def test_purge_removes_only_that_orgs_master(store) -> None:
    for org in ("org-a", "org-b"):
        store.upsert_products(org, [BREAKER])
        store.upsert_customers(org, [ACME])
        store.learn_alias(org, "breaker", "BRK-20", None, "review")
        store.learn_purchase(org, "C001", "BRK-20")

    store.purge("org-a")

    assert (store.list_products("org-a"), store.list_customers("org-a")) == ([], [])
    assert store.aliases("org-a") == []
    assert store.bought("org-a", "C001") == set()
    assert len(store.list_products("org-b")) == 1 and len(store.aliases("org-b")) == 1
    assert store.bought("org-b", "C001") == {"BRK-20"}


def test_what_a_customer_has_ordered_is_remembered_per_customer(store) -> None:
    store.learn_purchase("org-a", "C001", "BRK-20")
    store.learn_purchase("org-a", "C001", "BRK-20")
    store.learn_purchase("org-a", "C002", "CAB-25")

    assert store.bought("org-a", "C001") == {"BRK-20"}
    assert store.bought("org-a", "C002") == {"CAB-25"}
    assert store.bought("org-a", "C003") == set()
    assert store.bought("org-b", "C001") == set()


def test_the_demo_org_gets_the_packaged_catalogue(store) -> None:
    seed_demo_master(store)
    seed_demo_master(store)  # seeding again changes nothing

    products = store.list_products(DEMO_ORG_ID)
    assert len(products) > 20
    assert all(p.price_cents and p.moq for p in products)
    assert len(store.list_customers(DEMO_ORG_ID)) > 5
    assert any(a.source == "catalogue" for a in store.aliases(DEMO_ORG_ID))
    assert store.list_products("org-a") == []

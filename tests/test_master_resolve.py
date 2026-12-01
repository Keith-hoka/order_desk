"""Mention -> SKU and sender -> customer, against one org's master."""

from order_desk.api.master import Alias, MasterCustomer, MasterProduct
from order_desk.fulfillment.master_resolve import resolve_customer, resolve_line

PRODUCTS = [
    MasterProduct("BRK-20", "20A single pole breaker", "pcs"),
    MasterProduct("BRK-32", "32A single pole breaker", "pcs"),
    MasterProduct("CAB-25", "2.5mm twin and earth cable 100m", "roll"),
    MasterProduct("LED-12", "LED batten 1200mm 40W", "each"),
]
ALIASES = [
    Alias("the usual breakers", "BRK-32", "C001", "review"),
    Alias("the usual breakers", "BRK-20", None, "review"),
    Alias("t&e 2.5", "CAB-25", None, "history"),
]
ACME = MasterCustomer("C001", "Acme Electrical Pty Ltd", ("orders@acme.test", "acme.test"))
HARBOUR = MasterCustomer("C002", "Harbour Sparks", ("tony@harbour.test",))
CUSTOMERS = [ACME, HARBOUR]


def test_a_sku_code_written_in_the_mention_wins() -> None:
    line = resolve_line("12 x BRK-32 breakers please", PRODUCTS, ALIASES, None)

    assert (line.sku, line.method, line.score) == ("BRK-32", "code", 100.0)


def test_a_customers_own_alias_beats_the_orgs() -> None:
    assert resolve_line("The usual  breakers", PRODUCTS, ALIASES, "C001").sku == "BRK-32"
    assert resolve_line("the usual breakers", PRODUCTS, ALIASES, "C002").sku == "BRK-20"
    assert resolve_line("the usual breakers", PRODUCTS, ALIASES, None).method == "alias"


def test_an_exact_name_matches() -> None:
    line = resolve_line("led batten 1200MM 40w", PRODUCTS, ALIASES, None)

    assert (line.sku, line.name, line.method) == ("LED-12", "LED batten 1200mm 40W", "name")


def test_a_close_name_is_a_fuzzy_match_with_candidates() -> None:
    line = resolve_line("20A single pole breakers", PRODUCTS, ALIASES, None)

    assert (line.sku, line.method) == ("BRK-20", "fuzzy")
    assert 80 <= line.score < 100
    assert [c.sku for c in line.candidates[:2]] == ["BRK-20", "BRK-32"]
    assert len(line.candidates) <= 5


def test_nothing_close_is_unresolved_but_still_offers_candidates() -> None:
    line = resolve_line("junction box IP66", PRODUCTS, ALIASES, None)

    assert (line.sku, line.method) == (None, "unresolved")
    assert line.candidates  # the picker's starting list


def test_an_alias_to_a_product_that_is_gone_is_ignored() -> None:
    aliases = [Alias("old part", "GONE-1", None, "review")]

    assert resolve_line("old part", PRODUCTS, aliases, None).method == "unresolved"


def test_an_empty_master_resolves_nothing() -> None:
    line = resolve_line("anything", [], [], None)

    assert (line.sku, line.method, line.candidates) == (None, "unresolved", [])


def test_customer_by_sender_address_then_domain() -> None:
    assert resolve_customer("Tony <tony@harbour.test>", None, CUSTOMERS, set()).code == "C002"
    by_domain = resolve_customer("someone.new@acme.test", None, CUSTOMERS, set())
    assert (by_domain.code, by_domain.method) == ("C001", "domain")


def test_the_orgs_own_address_is_never_a_customer() -> None:
    own = MasterCustomer("C009", "Ourselves", ("sales@wholesaler.test", "wholesaler.test"))

    found = resolve_customer("sales@wholesaler.test", None, [own], {"wholesaler.test"})

    assert found is None


def test_customer_by_the_name_on_the_document() -> None:
    exact = resolve_customer(None, "acme electrical pty ltd", CUSTOMERS, set())
    close = resolve_customer("someone@gmail.test", "Harbor Sparks", CUSTOMERS, set())

    assert (exact.code, exact.method) == ("C001", "name")
    assert (close.code, close.method) == ("C002", "fuzzy_name")


def test_an_unknown_sender_and_name_is_no_customer() -> None:
    assert resolve_customer("x@nowhere.test", "Nobody We Know", CUSTOMERS, set()) is None
    assert resolve_customer(None, None, CUSTOMERS, set()) is None


def test_a_wording_close_to_a_known_alias_is_a_fuzzy_match() -> None:
    """What the org has called a product before counts like its name does."""
    line = resolve_line("t&e 2.5 mm", PRODUCTS, ALIASES, None)

    assert (line.sku, line.method) == ("CAB-25", "fuzzy")
    assert line.candidates[0].sku == "CAB-25"
    assert len({c.sku for c in line.candidates}) == len(line.candidates)


def test_one_customers_wording_does_not_decide_anothers_match() -> None:
    """An alias learned for one customer is that customer's shorthand: the
    same words from someone else must not resolve through it."""
    aliases = [Alias("the usual blue ones", "BRK-32", "C001", "review")]

    theirs = resolve_line("the usual blue ones", PRODUCTS, aliases, "C001")
    others = resolve_line("the usual blue ones", PRODUCTS, aliases, "C002")

    assert (theirs.sku, theirs.method) == ("BRK-32", "alias")
    assert others.sku is None
    assert all(c.score < 80 for c in others.candidates)


def test_a_bare_number_in_a_mention_is_not_taken_for_a_product_code() -> None:
    products = [*PRODUCTS, MasterProduct("100", "Cable tie 100mm", "bag")]

    in_text = resolve_line("2.5mm twin and earth cable 100 m", products, [], None)
    alone = resolve_line("100", products, [], None)

    assert in_text.sku == "CAB-25"
    assert (alone.sku, alone.method) == ("100", "code")


def test_a_customer_on_a_public_mail_domain_is_matched_by_their_address() -> None:
    """The org's own mailbox being on gmail.com does not make every gmail
    sender a colleague."""
    buyer = MasterCustomer("C003", "Corner Shop", ("buyer@gmail.com",))
    own = {"sales.wholesaler@gmail.com"}

    assert resolve_customer("buyer@gmail.com", None, [buyer], own).code == "C003"
    assert resolve_customer("sales.wholesaler@gmail.com", None, [buyer], own) is None

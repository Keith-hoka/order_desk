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
    line = resolve_line("the usual breaker", PRODUCTS, ALIASES, None)

    assert (line.sku, line.method) == ("BRK-20", "fuzzy")
    assert line.candidates[0].sku == "BRK-20"
    # a size written another way than the alias has it is not the alias
    assert resolve_line("t&e 2.5 mm", PRODUCTS, ALIASES, None).sku is None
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


VARIANTS = [
    MasterProduct("LED-B600-30", "LED batten 600mm 20W 3000K", "each"),
    MasterProduct("LED-B600-40", "LED batten 600mm 20W 4000K", "each"),
    MasterProduct("LED-B600-60", "LED batten 600mm 20W 6000K", "each"),
    MasterProduct("SOL-6-30", "6mm solar DC cable twin 30m", "roll"),
    MasterProduct("SOL-6-50", "6mm solar DC cable twin 50m", "roll"),
    MasterProduct("SOL-6-100", "6mm solar DC cable twin 100m", "roll"),
    MasterProduct("TPS-25-100", "2.5mm twin and earth cable 100m", "roll"),
    MasterProduct("TPS-4-100", "4.0mm twin and earth cable 100m", "roll"),
    MasterProduct("LUG-6", "6mm2 copper cable lug bag of 10", "bag"),
    MasterProduct("LUG-16", "16mm2 copper cable lug bag of 10", "bag"),
]


def test_a_shortened_name_matches_when_one_product_alone_has_every_word() -> None:
    line = resolve_line("4.0mm twin and earth", VARIANTS, [], None)

    assert (line.sku, line.method) == ("TPS-4-100", "fuzzy")


def test_a_courtesy_word_is_not_part_of_the_product() -> None:
    line = resolve_line("16mm2 copper cable lug pls", VARIANTS, [], None)

    assert (line.sku, line.method) == ("LUG-16", "fuzzy")


def test_variants_that_fit_equally_are_left_for_a_person_not_picked_between() -> None:
    """The customer did not say which colour temperature: all three fit, and
    taking the first would key in a wrong order one time in three."""
    line = resolve_line("LED batten 600mm 20W", VARIANTS, [], None)

    assert (line.sku, line.method) == (None, "unresolved")
    assert {c.sku for c in line.candidates[:3]} == {"LED-B600-30", "LED-B600-40", "LED-B600-60"}


def test_variants_with_names_of_different_lengths_fit_equally_too() -> None:
    line = resolve_line("6mm solar DC cable", VARIANTS, [], None)

    assert line.sku is None
    assert {c.sku for c in line.candidates[:3]} == {"SOL-6-30", "SOL-6-50", "SOL-6-100"}


def test_a_word_no_product_has_leaves_the_line_open_with_the_family_first() -> None:
    line = resolve_line("600mm 20W 灯", VARIANTS, [], None)

    assert line.sku is None
    assert {c.sku for c in line.candidates[:3]} == {"LED-B600-30", "LED-B600-40", "LED-B600-60"}


def test_a_product_of_another_rating_is_not_a_close_name() -> None:
    """16A is not in the list. The 20A breaker's name is nine-tenths the same
    words, and keying it in would send the wrong part."""
    line = resolve_line("16A single pole breaker", PRODUCTS, [], None)

    assert line.sku is None
    assert line.candidates[0].sku in ("BRK-20", "BRK-32")


def test_a_size_written_another_way_is_the_same_size() -> None:
    assert resolve_line("4mm twin and earth cable", VARIANTS, [], None).sku == "TPS-4-100"
    assert resolve_line("twin and earth 2.5 mm 100 m", VARIANTS, [], None).sku == "TPS-25-100"


def test_what_the_customer_ordered_before_decides_between_equal_variants() -> None:
    bought = {"LED-B600-40", "TPS-4-100"}

    line = resolve_line("LED batten 600mm 20W", VARIANTS, [], "C001", bought)

    assert (line.sku, line.method) == ("LED-B600-40", "history")


def test_two_variants_ordered_before_are_still_a_tie() -> None:
    bought = {"LED-B600-40", "LED-B600-60"}

    line = resolve_line("LED batten 600mm 20W", VARIANTS, [], "C001", bought)

    assert (line.sku, line.method) == (None, "unresolved")
    assert {c.sku for c in line.candidates[:2]} == bought


def test_history_puts_a_product_first_but_never_decides_a_line_with_an_unknown_word() -> None:
    line = resolve_line("600mm 20W 灯", VARIANTS, [], "C001", {"LED-B600-60"})

    assert line.sku is None
    assert line.candidates[0].sku == "LED-B600-60"


def test_two_neighbouring_letters_swapped_is_a_typo_but_a_changed_letter_is_another_word() -> None:
    assert resolve_line("16mm2 copper cabel lug", VARIANTS, [], None).sku == "LUG-16"
    assert resolve_line("16mm2 copper table lug", VARIANTS, [], None).sku is None


def test_a_plural_is_the_same_word_however_short() -> None:
    assert resolve_line("16mm2 copper cable lugs", VARIANTS, [], None).sku == "LUG-16"


def test_one_letter_changed_in_a_long_word_is_still_another_word() -> None:
    products = [MasterProduct("CON-20", "20mm rigid conduit 4m", "length")]

    assert resolve_line("20mm rigid conduit 4m grey", products, [], None).sku is None
    assert resolve_line("20mm rigid conduct 4m", products, [], None).sku is None
    assert resolve_line("20mm rigid conduits 4m", products, [], None).sku == "CON-20"


def test_a_bare_number_is_not_a_size() -> None:
    """ "conduit 20" may mean 20mm or 20 metres: no unit, no match."""
    products = [MasterProduct("CON-25", "conduit 25mm 20m", "length")]

    assert resolve_line("conduit 20", products, [], None).sku is None
    assert resolve_line("conduit 20m 25mm", products, [], None).sku == "CON-25"


def test_a_short_word_with_a_letter_missing_is_another_word() -> None:
    products = [MasterProduct("CVR-B", "black cover plate", "each")]

    assert resolve_line("back cover plate", products, [], None).sku is None
    assert resolve_line("black cover plat", products, [], None).sku is None
    assert resolve_line("blakc cover plate", products, [], None).sku == "CVR-B"

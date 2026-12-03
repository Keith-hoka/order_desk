"""An item's resolution: who the customer is and which SKU each line means.

Computed against the org's master and stored on the item, so the review
screen shows it and fulfilment uses exactly what the reviewer saw. A
reviewer's pick always wins over the resolver. Resolution raises its own
checks: an unresolved customer or line blocks approve; a fuzzy match, a tie
decided by what the customer ordered before, a quantity outside the product's
range or a unit that disagrees with the product's only flag -- they are for a
person to look at, never a hold.
"""

from __future__ import annotations

from dataclasses import asdict

from order_desk.api.master import MasterProduct, MasterStore
from order_desk.flywheel.corrections import apply_edits
from order_desk.fulfillment.master_resolve import (
    CustomerResolution,
    LineResolution,
    resolve_customer,
    resolve_line,
)
from order_desk.review.checks import WEIGHTS, check, priority_of
from order_desk.review.priority import ReviewItem, priority_score

# anyone can hold an address at these: never an org's own *domain*, and never
# a domain an org may claim for single sign-on
PUBLIC_MAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "yahoo.com",
        "icloud.com",
        "qq.com",
        "foxmail.com",
        "163.com",
        "126.com",
    }
)

SKU_UNRESOLVED = "sku_unresolved"
SKU_FUZZY = "sku_fuzzy"
SKU_HISTORY = "sku_history"
CUSTOMER_UNRESOLVED = "customer_unresolved"
QUANTITY_BELOW_MOQ = "quantity_below_moq"
QUANTITY_ABOVE_MAX = "quantity_above_max"
UNIT_MISMATCH = "unit_mismatch"

WEIGHTS.update(
    {
        SKU_UNRESOLVED: 10.0,
        CUSTOMER_UNRESOLVED: 10.0,
        SKU_FUZZY: 4.0,
        SKU_HISTORY: 4.0,
        QUANTITY_BELOW_MOQ: 4.0,
        QUANTITY_ABOVE_MAX: 4.0,
        UNIT_MISMATCH: 4.0,
    }
)
RESOLUTION_CODES = frozenset(
    {
        SKU_UNRESOLVED,
        SKU_FUZZY,
        SKU_HISTORY,
        CUSTOMER_UNRESOLVED,
        QUANTITY_BELOW_MOQ,
        QUANTITY_ABOVE_MAX,
        UNIT_MISMATCH,
    }
)

# words that mean the same unit; a unit outside every group only equals itself
_UNIT_GROUPS = (
    {"each", "ea", "pc", "pcs", "piece", "pieces", "unit", "units", "个", "只", "件", "個"},
    {"roll", "rolls", "reel", "reels", "卷", "捲"},
    {"box", "boxes", "bx", "ctn", "ctns", "carton", "cartons", "箱"},
    {"bag", "bags", "包", "袋"},
    {"m", "metre", "metres", "meter", "meters", "米"},
    {"length", "lengths", "根", "条", "條"},
    {"pack", "packs", "pk", "pkt", "packet", "packets"},
    {"pallet", "pallets", "托", "板"},
)


def _same_unit(written: str, product_unit: str) -> bool:
    a, b = written.strip().lower(), product_unit.strip().lower()
    return a == b or any(a in group and b in group for group in _UNIT_GROUPS)


def _line_checks(i: int, line: dict, product: MasterProduct | None, method: str) -> list[dict]:
    path = f"line_items.{i}"
    if product is None:
        return [check(SKU_UNRESOLVED, path)]
    guessed = {"fuzzy": SKU_FUZZY, "history": SKU_HISTORY}
    found = [check(guessed[method], path)] if method in guessed else []
    quantity, unit = line.get("quantity"), line.get("unit_text")
    if isinstance(quantity, int):
        if product.moq is not None and quantity < product.moq:
            found.append(check(QUANTITY_BELOW_MOQ, f"{path}.quantity", moq=product.moq))
        if product.max_qty is not None and quantity > product.max_qty:
            found.append(check(QUANTITY_ABOVE_MAX, f"{path}.quantity", max=product.max_qty))
    if unit and product.unit and not _same_unit(unit, product.unit):
        found.append(check(UNIT_MISMATCH, f"{path}.unit_text", unit=product.unit))
    return found


def resolve_item(item: ReviewItem, master: MasterStore, own_domains: set[str]) -> None:
    """Set the item's resolution, its resolution checks and its priority."""
    kept = [c for c in item.checks if c["code"] not in RESOLUTION_CODES]
    found: list[dict] = []
    item.resolution = None
    if item.extraction is not None or item.edits:
        org_id, picks = item.org_id, item.picks or {}
        products = master.list_products(org_id)
        by_sku = {p.sku: p for p in products}
        aliases = master.aliases(org_id)

        picked = master.get_customer(org_id, picks.get("customer") or "")
        customer = (
            CustomerResolution(picked.code, picked.name, "pick")
            if picked
            else resolve_customer(
                item.sender, item.customer_name_text, master.list_customers(org_id), own_domains
            )
        )
        if customer is None:
            found.append(check(CUSTOMER_UNRESOLVED))

        lines = []
        bought = master.bought(org_id, customer.code) if customer else set()
        order = apply_edits(item.extraction, item.edits)
        # a pick is for a line that exists: one left behind by a deleted line
        # would otherwise point at nothing, or at its neighbour
        valid = {str(i) for i in range(len(order["line_items"]))}
        if picks.get("lines"):
            item.picks = {**picks, "lines": {i: s for i, s in picks["lines"].items() if i in valid}}
            picks = item.picks
        for i, line in enumerate(order["line_items"]):
            resolved = resolve_line(
                line.get("product_text") or "",
                products,
                aliases,
                customer and customer.code,
                bought,
            )
            pick = by_sku.get((picks.get("lines") or {}).get(str(i), ""))
            if pick is not None:
                resolved = LineResolution(pick.sku, pick.name, "pick", 100.0, resolved.candidates)
            lines.append(asdict(resolved))
            found += _line_checks(i, line, by_sku.get(resolved.sku or ""), resolved.method)
        item.resolution = {"customer": asdict(customer) if customer else None, "lines": lines}

    item.checks = kept + found
    band = sum(1 for f in item.field_flags if f.in_band)
    item.priority = priority_score(band, len(item.asks), len(item.violations)) + priority_of(
        item.checks
    )


def own_domains(state, org_id: str) -> set[str]:
    """The org's own email domains (or whole addresses, on a public mail
    service): its members' and its mailbox's. A message from one of these is
    a colleague forwarding, never a customer ordering."""
    addresses = [user.email for user in state.users.list_org(org_id)]
    addresses.append(state.org_settings.get_mailbox(org_id)["address"])
    own = set()
    for address in (a.lower() for a in addresses if "@" in a):
        domain = address.rpartition("@")[2]
        # on a public mail service only the address itself is the org's: its
        # customers may well write from the same service
        own.add(address if domain in PUBLIC_MAIL_DOMAINS else domain)
    return own


def is_own(address: str, own: set[str]) -> bool:
    return address in own or address.rpartition("@")[2] in own


def required_header_fields(org_id: str) -> tuple[str, ...]:
    """Header fields an order must state to be approved. The demo org keeps
    the all-four rule its queue was built for; real orders rarely state them
    all, so any other org requires none."""
    from order_desk.api.tenancy import DEMO_ORG_ID

    if org_id == DEMO_ORG_ID:
        return (
            "customer_po_text",
            "delivery_address_text",
            "buyer_name_text",
            "requested_date_text",
        )
    return ()


def approve_blockers(item: ReviewItem) -> list[str]:
    """Paths that stop an approve: a required header field, a line without a
    quantity or a SKU, an unknown customer, or no lines at all. Quantity and
    unit flags are for a person to weigh, never a block."""
    order = apply_edits(item.extraction, item.edits)
    missing = [f for f in required_header_fields(item.org_id) if not order.get(f)]
    resolution = item.resolution or {"customer": None, "lines": []}
    if resolution["customer"] is None:
        missing.append("customer")
    if not order["line_items"]:
        missing.append("line_items")
    for i, line in enumerate(order["line_items"]):
        if not line.get("product_text"):
            missing.append(f"line_items.{i}.product_text")
        quantity = line.get("quantity")
        if not (isinstance(quantity, int) and quantity > 0):
            # an edit that left "ten" or -5 there is not a quantity to send
            missing.append(f"line_items.{i}.quantity")
        if resolution["lines"][i]["sku"] is None:
            missing.append(f"line_items.{i}.sku")
    return missing


def learn_from_approval(item: ReviewItem, master: MasterStore, own: set[str]) -> None:
    """Remember what the reviewer chose: a picked SKU becomes this customer's
    alias for that mention, every product on the order becomes something this
    customer orders, and a picked customer learns the sender -- unless the
    sender is the org itself."""
    from email.utils import parseaddr

    picks, resolution = item.picks or {}, item.resolution
    customer = resolution["customer"]["code"]
    order = apply_edits(item.extraction, item.edits)
    for index, sku in (picks.get("lines") or {}).items():
        mention = order["line_items"][int(index)].get("product_text")
        if mention:
            master.learn_alias(item.org_id, mention, sku, customer, "review")
    for line in resolution["lines"]:
        master.learn_purchase(item.org_id, customer, line["sku"])
    address = parseaddr(item.sender or "")[1].lower()
    if picks.get("customer") and "@" in address and not is_own(address, own):
        master.learn_sender(item.org_id, address, customer)

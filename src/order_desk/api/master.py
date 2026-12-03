"""An org's own products, customers and learned aliases (Phase 13.2).

The research pipeline resolved every mention against one packaged catalogue.
A real customer has their own SKUs and their own customers, so each org keeps
a master: products to resolve mentions against, customers to match a sender
to, and aliases -- what a mention turned out to mean -- learned from the
review screen. Nothing here is shared between orgs.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.catalog import normalize


@dataclass(frozen=True)
class MasterProduct:
    sku: str
    name: str
    unit: str = ""
    moq: int | None = None
    max_qty: int | None = None
    price_cents: int | None = None
    active: bool = True


@dataclass(frozen=True)
class MasterCustomer:
    code: str
    name: str
    # sender addresses and domains this customer orders from, lower case
    senders: tuple[str, ...] = ()


@dataclass(frozen=True)
class Alias:
    mention: str  # normalised
    sku: str
    customer_code: str | None  # None: holds for every customer of the org
    source: str  # "review" | "history" | "catalogue"
    uses: int = 1


class MasterStore(Protocol):
    def upsert_products(self, org_id: str, products: list[MasterProduct]) -> None: ...
    def list_products(self, org_id: str) -> list[MasterProduct]:
        """The org's active products, by SKU."""
        ...

    def get_product(self, org_id: str, sku: str) -> MasterProduct | None: ...
    def search_products(self, org_id: str, query: str, limit: int = 20) -> list[MasterProduct]:
        """Active products whose code or name contains the query."""
        ...

    def deactivate_missing(self, org_id: str, keep: set[str]) -> int: ...
    def upsert_customers(self, org_id: str, customers: list[MasterCustomer]) -> None: ...
    def list_customers(self, org_id: str) -> list[MasterCustomer]: ...
    def get_customer(self, org_id: str, code: str) -> MasterCustomer | None: ...
    def learn_sender(self, org_id: str, sender: str, code: str) -> None: ...
    def learn_alias(
        self, org_id: str, mention: str, sku: str, customer_code: str | None, source: str
    ) -> None:
        """Remember what a mention meant; the last pick wins."""
        ...

    def aliases(self, org_id: str) -> list[Alias]: ...
    def learn_purchase(self, org_id: str, customer_code: str, sku: str) -> None:
        """Remember that this customer was keyed in for this product."""
        ...

    def bought(self, org_id: str, customer_code: str) -> set[str]:
        """Every SKU the customer has ordered before."""
        ...

    def delete_alias(self, org_id: str, mention: str, customer_code: str | None) -> None: ...
    def purge(self, org_id: str) -> None: ...


def seed_demo_master(store: MasterStore) -> None:
    """Give the demo org the packaged catalogue and customer book as its
    master, so the demo runs through the same code as a real customer."""
    from order_desk.catalog import load_catalog
    from order_desk.customers import load_customers

    if store.list_products(DEMO_ORG_ID):
        return
    catalog = load_catalog()
    store.upsert_products(
        DEMO_ORG_ID,
        [
            MasterProduct(p.sku, p.name, p.unit, p.moq, p.max_qty, p.unit_price_cents, p.active)
            for p in catalog.products
        ],
    )
    for product in catalog.products:
        for alias in product.aliases:
            store.learn_alias(DEMO_ORG_ID, alias, product.sku, None, "catalogue")
    store.upsert_customers(
        DEMO_ORG_ID,
        [
            MasterCustomer(c.customer_id, c.company, (*[k.email for k in c.contacts], *c.domains))
            for c in load_customers().customers
        ],
    )


class InMemoryMasterStore:
    def __init__(self) -> None:
        self._products: dict[tuple[str, str], MasterProduct] = {}
        self._customers: dict[tuple[str, str], MasterCustomer] = {}
        self._aliases: dict[tuple[str, str | None, str], Alias] = {}
        self._purchases: set[tuple[str, str, str]] = set()

    def upsert_products(self, org_id: str, products: list[MasterProduct]) -> None:
        for product in products:
            self._products[(org_id, product.sku)] = product

    def _org_products(self, org_id: str) -> list[MasterProduct]:
        found = [p for (org, _), p in self._products.items() if org == org_id and p.active]
        return sorted(found, key=lambda p: p.sku)

    def list_products(self, org_id: str) -> list[MasterProduct]:
        return self._org_products(org_id)

    def get_product(self, org_id: str, sku: str) -> MasterProduct | None:
        return self._products.get((org_id, sku))

    def search_products(self, org_id: str, query: str, limit: int = 20) -> list[MasterProduct]:
        needle = query.strip().lower()
        found = [
            p
            for p in self._org_products(org_id)
            if needle in p.sku.lower() or needle in p.name.lower()
        ]
        return found[:limit]

    def deactivate_missing(self, org_id: str, keep: set[str]) -> int:
        gone = [p for p in self._org_products(org_id) if p.sku not in keep]
        for product in gone:
            self._products[(org_id, product.sku)] = replace(product, active=False)
        return len(gone)

    def upsert_customers(self, org_id: str, customers: list[MasterCustomer]) -> None:
        for customer in customers:
            self._customers[(org_id, customer.code)] = customer

    def list_customers(self, org_id: str) -> list[MasterCustomer]:
        found = [c for (org, _), c in self._customers.items() if org == org_id]
        return sorted(found, key=lambda c: c.code)

    def get_customer(self, org_id: str, code: str) -> MasterCustomer | None:
        return self._customers.get((org_id, code))

    def learn_sender(self, org_id: str, sender: str, code: str) -> None:
        customer = self._customers[(org_id, code)]
        sender = sender.strip().lower()
        if sender not in customer.senders:
            self._customers[(org_id, code)] = replace(customer, senders=(*customer.senders, sender))

    def learn_alias(
        self, org_id: str, mention: str, sku: str, customer_code: str | None, source: str
    ) -> None:
        key = (org_id, customer_code, normalize(mention))
        uses = self._aliases[key].uses + 1 if key in self._aliases else 1
        self._aliases[key] = Alias(key[2], sku, customer_code, source, uses)

    def aliases(self, org_id: str) -> list[Alias]:
        found = [a for (org, _, _), a in self._aliases.items() if org == org_id]
        return sorted(found, key=lambda a: (a.mention, a.customer_code or ""))

    def learn_purchase(self, org_id: str, customer_code: str, sku: str) -> None:
        self._purchases.add((org_id, customer_code, sku))

    def bought(self, org_id: str, customer_code: str) -> set[str]:
        return {sku for org, code, sku in self._purchases if (org, code) == (org_id, customer_code)}

    def delete_alias(self, org_id: str, mention: str, customer_code: str | None) -> None:
        self._aliases.pop((org_id, customer_code, normalize(mention)), None)

    def purge(self, org_id: str) -> None:
        for table in (self._products, self._customers, self._aliases):
            for key in [k for k in table if k[0] == org_id]:
                del table[key]
        self._purchases = {p for p in self._purchases if p[0] != org_id}

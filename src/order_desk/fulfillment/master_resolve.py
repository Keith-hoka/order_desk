"""Resolve a mention to one of the org's SKUs, and a sender to a customer.

Deterministic, against the org's own master, never a model's guess. In order:
a SKU code written in the mention; what this customer has called it before;
what anyone in the org has called it; the exact product name; a close name.
Anything weaker is left unresolved, with the nearest products offered for a
person to pick from.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from email.utils import parseaddr

from rapidfuzz import fuzz, process

from order_desk.api.master import Alias, MasterCustomer, MasterProduct
from order_desk.catalog import normalize

FUZZY_THRESHOLD = 80.0
CUSTOMER_FUZZY_THRESHOLD = 85.0
MAX_CANDIDATES = 5


@dataclass(frozen=True)
class Candidate:
    sku: str
    name: str
    score: float


@dataclass(frozen=True)
class LineResolution:
    sku: str | None
    name: str | None
    method: str  # "code" | "alias" | "name" | "fuzzy" | "pick" | "unresolved"
    score: float
    candidates: list[Candidate] = field(default_factory=list)


@dataclass(frozen=True)
class CustomerResolution:
    code: str
    name: str
    method: str  # "sender" | "domain" | "name" | "fuzzy_name" | "pick"


def _candidates(
    mention: str, products: list[MasterProduct], aliases: list[Alias]
) -> list[Candidate]:
    """The nearest products, by name or by anything the org has called them:
    each product scored by its closest wording, best first."""
    by_sku = {p.sku: p for p in products}
    wordings = [(normalize(p.name), p.sku) for p in products]
    wordings += [(a.mention, a.sku) for a in aliases if a.sku in by_sku]  # already scoped
    norm = normalize(mention)
    best: dict[str, float] = {}
    for wording, sku in wordings:
        score = float(fuzz.token_sort_ratio(norm, wording))
        best[sku] = max(score, best.get(sku, 0.0))
    ranked = sorted(best.items(), key=lambda entry: (-entry[1], entry[0]))[:MAX_CANDIDATES]
    return [Candidate(sku, by_sku[sku].name, score) for sku, score in ranked]


def _code_in(mention: str, products: list[MasterProduct]) -> MasterProduct | None:
    """A product whose code is written in the mention. A code that is only
    digits counts when it is the whole mention: "100" inside "cable 100 m" is
    a length, not an item code."""
    tokens = {t.strip(".,;:()").upper() for t in mention.split()}
    whole = mention.strip().upper()
    for product in products:
        code = product.sku.upper()
        if code == whole or (code in tokens and not code.isdigit()):
            return product
    return None


def resolve_line(
    mention: str,
    products: list[MasterProduct],
    aliases: list[Alias],
    customer_code: str | None,
) -> LineResolution:
    # only what this customer, or the org as a whole, has called a product:
    # another customer's shorthand must not decide this customer's match
    aliases = [a for a in aliases if a.customer_code in (None, customer_code)]
    candidates = _candidates(mention, products, aliases)
    by_sku = {p.sku: p for p in products}

    def hit(product: MasterProduct, method: str, score: float = 100.0) -> LineResolution:
        return LineResolution(product.sku, product.name, method, score, candidates)

    coded = _code_in(mention, products)
    if coded is not None:
        return hit(coded, "code")
    norm = normalize(mention)
    known = {(a.customer_code, a.mention): a.sku for a in aliases}
    for owner in (customer_code, None) if customer_code else (None,):
        sku = known.get((owner, norm))
        if sku in by_sku:
            return hit(by_sku[sku], "alias")
    named = next((p for p in products if normalize(p.name) == norm), None)
    if named is not None:
        return hit(named, "name")
    if candidates and candidates[0].score >= FUZZY_THRESHOLD:
        return hit(by_sku[candidates[0].sku], "fuzzy", candidates[0].score)
    return LineResolution(None, None, "unresolved", 0.0, candidates)


_COMPANY_NOISE = re.compile(r"\b(pty|ltd|limited|co|inc|llc)\b\.?", re.IGNORECASE)


def _company(name: str) -> str:
    return normalize(_COMPANY_NOISE.sub("", name))


def resolve_customer(
    sender: str | None,
    name_text: str | None,
    customers: list[MasterCustomer],
    own_domains: set[str],
) -> CustomerResolution | None:
    """Who is ordering: the sender's address, then its domain -- never one of
    the org's own (`own_domains` holds its domains, and whole addresses where
    the domain is a public mail service) -- then the company name written on
    the document."""
    address = parseaddr(sender or "")[1].lower()
    domain = address.rpartition("@")[2]
    if address and domain not in own_domains and address not in own_domains:
        for method, key in (("sender", address), ("domain", domain)):
            for customer in customers:
                if key in customer.senders:
                    return CustomerResolution(customer.code, customer.name, method)
    if name_text:
        wanted = _company(name_text)
        names = {c.code: _company(c.name) for c in customers}
        exact = next((code for code, name in names.items() if name == wanted), None)
        best = process.extractOne(wanted, names, scorer=fuzz.token_sort_ratio)
        by_code = {c.code: c for c in customers}
        if exact is not None:
            return CustomerResolution(exact, by_code[exact].name, "name")
        if best is not None and best[1] >= CUSTOMER_FUZZY_THRESHOLD:
            return CustomerResolution(best[2], by_code[best[2]].name, "fuzzy_name")
    return None

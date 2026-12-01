"""Resolve a mention to one of the org's SKUs, and a sender to a customer.

Deterministic, against the org's own master, never a model's guess. In order:
a SKU code written in the mention; what this customer has called it before;
what anyone in the org has called it; the exact product name; the one product
that has every word the customer wrote. Several products that fit equally are
never picked between, unless this customer has ordered exactly one of them
before; otherwise the line is left for a person, with them offered first.
"""

from __future__ import annotations

import re
from collections.abc import Set
from dataclasses import dataclass, field
from email.utils import parseaddr
from functools import lru_cache

from rapidfuzz import fuzz, process
from rapidfuzz.distance import DamerauLevenshtein

from order_desk.api.master import Alias, MasterCustomer, MasterProduct
from order_desk.catalog import normalize

CUSTOMER_FUZZY_THRESHOLD = 85.0
LONG_WORD = 6  # "strech" is "stretch"; "back" is not "black"
MAX_CANDIDATES = 5
# said to whoever reads the order, not about the product
COURTESY = frozenset({"pls", "plz", "please", "thanks", "thx"})
_SPEC = re.compile(r"(\d+(?:\.\d+)?)([a-z]*\d?)")  # 16mm2, 4.0mm, 100m, 20
_UNITS = frozenset({"mm", "cm", "m", "w", "kw", "a", "ma", "v", "k", "kg", "g", "l", "ml"})


@dataclass(frozen=True)
class Candidate:
    sku: str
    name: str
    score: float


@dataclass(frozen=True)
class LineResolution:
    sku: str | None
    name: str | None
    method: str  # "code" | "alias" | "name" | "fuzzy" | "history" | "pick" | "unresolved"
    score: float
    candidates: list[Candidate] = field(default_factory=list)


@dataclass(frozen=True)
class CustomerResolution:
    code: str
    name: str
    method: str  # "sender" | "domain" | "name" | "fuzzy_name" | "pick"


@lru_cache(maxsize=65536)  # a master's names are split once, not once per order line
def _words(text: str) -> tuple[str, ...]:
    """A wording as its words: courtesies dropped, and a number joined to the
    unit written after it ("100 m" is "100m")."""
    raw = [w.strip(".,;:()") for w in normalize(text).split()]
    raw = [w for w in raw if w and w not in COURTESY]
    words: list[str] = []
    for word in raw:
        if words and word in _UNITS and words[-1].replace(".", "", 1).isdigit():
            words[-1] += word
        else:
            words.append(word)
    return tuple(words)


@lru_cache(maxsize=65536)
def _same_word(written: str, word: str) -> bool:
    """Is the word the customer wrote this word of the product's? A size or
    rating must agree exactly, unit and all: 4mm is 4.0mm, but 16A is never
    20A and a bare 20 is neither 20mm nor 20m. A plain word may be a plural,
    have two neighbouring letters swapped, or -- in a word long enough that
    it cannot be mistaken for another -- one letter missing or doubled. One
    letter changed for another is another word ("cable", "table")."""
    if written == word:
        return True
    a, b = _SPEC.fullmatch(written), _SPEC.fullmatch(word)
    if a and b:
        return float(a[1]) == float(b[1]) and a[2] == b[2]
    if not (written.isalpha() and word.isalpha()):
        return False
    short, long = sorted((written, word), key=len)
    if len(short) >= 3 and long in (short + "s", short + "es"):
        return True
    if len(short) < 4 or DamerauLevenshtein.distance(written, word) != 1:
        return False
    if len(written) == len(word):
        return sorted(written) == sorted(word)
    return len(short) >= LONG_WORD


def _ranked(
    mention: str, products: list[MasterProduct], aliases: list[Alias], bought: Set[str]
) -> list[tuple[bool, Candidate]]:
    """Every product, the ones that explain most of the mention first: by how
    many of the customer's words its name (or anything the org has called it)
    has, then what this customer has ordered before, then by likeness. The
    flag says the product has every one of the words."""
    by_sku = {p.sku: p for p in products}
    wordings = [(normalize(p.name), p.sku) for p in products]
    wordings += [(a.mention, a.sku) for a in aliases if a.sku in by_sku]  # already scoped
    written = _words(mention)
    norm = " ".join(written)
    best: dict[str, tuple[int, float]] = {}
    for wording, sku in wordings:
        theirs = _words(wording)
        found = sum(1 for w in written if any(_same_word(w, t) for t in theirs))
        fit = (found, float(fuzz.token_sort_ratio(norm, wording)))
        best[sku] = max(fit, best.get(sku, (0, 0.0)))
    ranked = sorted(
        best.items(),
        key=lambda entry: (-entry[1][0], entry[0] not in bought, -entry[1][1], entry[0]),
    )
    return [
        (bool(written) and found == len(written), Candidate(sku, by_sku[sku].name, score))
        for sku, (found, score) in ranked
    ]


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
    bought: Set[str] = frozenset(),
) -> LineResolution:
    """`bought` is every SKU this customer has ordered before."""
    # only what this customer, or the org as a whole, has called a product:
    # another customer's shorthand must not decide this customer's match
    aliases = [a for a in aliases if a.customer_code in (None, customer_code)]
    ranked = _ranked(mention, products, aliases, bought)
    candidates = [candidate for _, candidate in ranked[:MAX_CANDIDATES]]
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
    fitting = [candidate for fits, candidate in ranked if fits]
    if len(fitting) == 1:
        return hit(by_sku[fitting[0].sku], "fuzzy", fitting[0].score)
    usual = [candidate for candidate in fitting if candidate.sku in bought]
    if len(usual) == 1:
        return hit(by_sku[usual[0].sku], "history", usual[0].score)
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

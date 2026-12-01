"""An org's product and customer master in the database."""

from __future__ import annotations

from sqlalchemy import Engine, delete, or_, select, update
from sqlalchemy.orm import Session

from order_desk.api.master import Alias, MasterCustomer, MasterProduct
from order_desk.catalog import normalize
from order_desk.db.models import AliasRow, CustomerRow, ProductRow, PurchaseRow

ORG_WIDE = ""  # the customer_code of an alias that holds for the whole org


def _product(row: ProductRow) -> MasterProduct:
    return MasterProduct(
        row.sku, row.name, row.unit, row.moq, row.max_qty, row.price_cents, row.active
    )


def _customer(row: CustomerRow) -> MasterCustomer:
    return MasterCustomer(row.code, row.name, tuple(row.senders))


class SqlMasterStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def upsert_products(self, org_id: str, products: list[MasterProduct]) -> None:
        with Session(self._engine) as session, session.begin():
            for p in products:
                session.merge(
                    ProductRow(
                        org_id=org_id,
                        sku=p.sku,
                        name=p.name,
                        unit=p.unit,
                        moq=p.moq,
                        max_qty=p.max_qty,
                        price_cents=p.price_cents,
                        active=p.active,
                    )
                )

    def _active(self, org_id: str):
        return (
            select(ProductRow)
            .where(ProductRow.org_id == org_id, ProductRow.active)
            .order_by(ProductRow.sku)
        )

    def list_products(self, org_id: str) -> list[MasterProduct]:
        with Session(self._engine) as session:
            return [_product(row) for row in session.scalars(self._active(org_id))]

    def get_product(self, org_id: str, sku: str) -> MasterProduct | None:
        with Session(self._engine) as session:
            row = session.get(ProductRow, (org_id, sku))
            return _product(row) if row else None

    def search_products(self, org_id: str, query: str, limit: int = 20) -> list[MasterProduct]:
        needle = query.strip()
        stmt = (
            self._active(org_id)
            .where(
                or_(
                    ProductRow.sku.icontains(needle, autoescape=True),
                    ProductRow.name.icontains(needle, autoescape=True),
                )
            )
            .limit(limit)
        )
        with Session(self._engine) as session:
            return [_product(row) for row in session.scalars(stmt)]

    def deactivate_missing(self, org_id: str, keep: set[str]) -> int:
        stmt = (
            update(ProductRow)
            .where(ProductRow.org_id == org_id, ProductRow.active, ProductRow.sku.not_in(keep))
            .values(active=False)
        )
        with Session(self._engine) as session, session.begin():
            return session.execute(stmt).rowcount

    def upsert_customers(self, org_id: str, customers: list[MasterCustomer]) -> None:
        with Session(self._engine) as session, session.begin():
            for c in customers:
                session.merge(
                    CustomerRow(org_id=org_id, code=c.code, name=c.name, senders=list(c.senders))
                )

    def list_customers(self, org_id: str) -> list[MasterCustomer]:
        stmt = select(CustomerRow).where(CustomerRow.org_id == org_id).order_by(CustomerRow.code)
        with Session(self._engine) as session:
            return [_customer(row) for row in session.scalars(stmt)]

    def get_customer(self, org_id: str, code: str) -> MasterCustomer | None:
        with Session(self._engine) as session:
            row = session.get(CustomerRow, (org_id, code))
            return _customer(row) if row else None

    def learn_sender(self, org_id: str, sender: str, code: str) -> None:
        sender = sender.strip().lower()
        with Session(self._engine) as session, session.begin():
            row = session.get(CustomerRow, (org_id, code), with_for_update=True)
            if sender not in row.senders:
                row.senders = [*row.senders, sender]

    def learn_alias(
        self, org_id: str, mention: str, sku: str, customer_code: str | None, source: str
    ) -> None:
        key = (org_id, customer_code or ORG_WIDE, normalize(mention))
        with Session(self._engine) as session, session.begin():
            row = session.get(AliasRow, key, with_for_update=True)
            if row is None:
                session.add(
                    AliasRow(
                        org_id=key[0],
                        customer_code=key[1],
                        mention=key[2],
                        sku=sku,
                        source=source,
                        uses=1,
                    )
                )
            else:
                row.sku, row.source, row.uses = sku, source, row.uses + 1

    def aliases(self, org_id: str) -> list[Alias]:
        stmt = (
            select(AliasRow)
            .where(AliasRow.org_id == org_id)
            .order_by(AliasRow.mention, AliasRow.customer_code)
        )
        with Session(self._engine) as session:
            return [
                Alias(row.mention, row.sku, row.customer_code or None, row.source, row.uses)
                for row in session.scalars(stmt)
            ]

    def learn_purchase(self, org_id: str, customer_code: str, sku: str) -> None:
        with Session(self._engine) as session, session.begin():
            session.merge(PurchaseRow(org_id=org_id, customer_code=customer_code, sku=sku))

    def bought(self, org_id: str, customer_code: str) -> set[str]:
        stmt = select(PurchaseRow.sku).where(
            PurchaseRow.org_id == org_id, PurchaseRow.customer_code == customer_code
        )
        with Session(self._engine) as session:
            return set(session.scalars(stmt))

    def delete_alias(self, org_id: str, mention: str, customer_code: str | None) -> None:
        with Session(self._engine) as session, session.begin():
            row = session.get(AliasRow, (org_id, customer_code or ORG_WIDE, normalize(mention)))
            if row is not None:
                session.delete(row)

    def purge(self, org_id: str) -> None:
        with Session(self._engine) as session, session.begin():
            for table in (ProductRow, CustomerRow, AliasRow, PurchaseRow):
                session.execute(delete(table).where(table.org_id == org_id))

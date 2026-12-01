"""Writing approved orders straight into the customer's own system.

A connector speaks one system's API. It reads that system's products and
customers into the org's master, and writes an approved order there as a
draft for the customer's staff to release: nothing a connector writes is
final in the other system.
"""

from __future__ import annotations

from typing import Protocol

from order_desk.api.master import MasterCustomer, MasterProduct

# kind -> the name people know the system by
KINDS = {"unleashed": "Unleashed"}


class ErpRejected(Exception):
    """The system refused, and would refuse the same request again: a wrong
    key, a customer it does not know, an order it will not take. The message
    is for the person who has to put it right."""


class ErpConnector(Protocol):
    def check(self) -> str:
        """Prove the connection works; returns a line saying what answered."""
        ...

    def products(self) -> list[MasterProduct]: ...
    def customers(self) -> list[MasterCustomer]: ...
    def create_order(self, order: dict) -> str:
        """Write the order as a draft and return the system's reference for
        it. Called again for the same order, it returns that reference and
        writes nothing."""
        ...


def connector_for(connection: dict, settings) -> ErpConnector | None:
    """The connector for an org's stored connection; None when it has none."""
    if connection["kind"] == "unleashed":
        from order_desk.erp.unleashed import UnleashedConnector

        return UnleashedConnector(
            connection["account"], connection["key"], settings.unleashed_api_url
        )
    return None

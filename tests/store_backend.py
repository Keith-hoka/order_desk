"""Which store implementations the API tests run against.

In-memory by default. With TEST_STORE_BACKEND=sql the same tests run on the
SQL stores -- in-memory SQLite, or the database TEST_DATABASE_URL names -- so
the whole API suite is the proof that the SQL stores behave identically.
"""

import os

from db_backends import fresh_engine

from order_desk.api.master import seed_demo_master
from order_desk.api.review_store import InMemoryReviewStore
from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.db.audit_log import SqlAuditLog
from order_desk.db.crypto import SecretBox
from order_desk.db.job_queue import SqlJobQueue
from order_desk.db.master import SqlMasterStore
from order_desk.db.org_settings import SqlOrgSettings
from order_desk.db.review_store import SqlReviewStore
from order_desk.db.users import SqlUserStore

SQL = os.environ.get("TEST_STORE_BACKEND") == "sql"
URL = os.environ.get("TEST_DATABASE_URL", "sqlite://")


TEST_CUSTOMER = "CUST-0001"


def seed_master(master) -> None:
    """The packaged catalogue and customers for the demo org and the test
    orgs, so an order for "small carton" resolves wherever a test puts it."""
    seed_demo_master(master)
    for org_id in ("org-a", "org-b"):
        master.upsert_products(org_id, master.list_products(DEMO_ORG_ID))
        master.upsert_customers(org_id, master.list_customers(DEMO_ORG_ID))
        for alias in master.aliases(DEMO_ORG_ID):
            master.learn_alias(org_id, alias.mention, alias.sku, None, alias.source)


def with_customer(items):
    """Give each test item a picked customer unless it names a sender: who
    ordered is not what most tests are about, and approve requires one."""
    for item in items:
        if not item.sender and not item.picks:
            item.picks = {"customer": TEST_CUSTOMER, "lines": {}}
    return items


def install_stores(app, items=None) -> None:
    """Give the app its stores; `items` seeds the review queue when given."""
    if not SQL:
        seed_master(app.state.master)
        if items is not None:
            app.state.review_store = InMemoryReviewStore(with_customer(items))
        return
    engine = fresh_engine(URL)
    app.state.org_settings = SqlOrgSettings(engine, SecretBox("test key"))
    app.state.audit = SqlAuditLog(engine)
    app.state.users = SqlUserStore(engine)
    app.state.jobs = SqlJobQueue(engine)
    app.state.master = SqlMasterStore(engine)
    seed_master(app.state.master)
    if items is not None:
        store = SqlReviewStore(engine)
        for item in with_customer(items):
            store.add_item(item)
        app.state.review_store = store

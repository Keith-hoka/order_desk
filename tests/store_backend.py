"""Which store implementations the API tests run against.

In-memory by default. With TEST_STORE_BACKEND=sql the same tests run on the
SQL stores -- in-memory SQLite, or the database TEST_DATABASE_URL names -- so
the whole API suite is the proof that the SQL stores behave identically.
"""

import os

from db_backends import fresh_engine

from order_desk.api.review_store import InMemoryReviewStore
from order_desk.db.audit_log import SqlAuditLog
from order_desk.db.crypto import SecretBox
from order_desk.db.job_queue import SqlJobQueue
from order_desk.db.org_settings import SqlOrgSettings
from order_desk.db.review_store import SqlReviewStore
from order_desk.db.users import SqlUserStore

SQL = os.environ.get("TEST_STORE_BACKEND") == "sql"
URL = os.environ.get("TEST_DATABASE_URL", "sqlite://")


def install_stores(app, items=None) -> None:
    """Give the app its stores; `items` seeds the review queue when given."""
    if not SQL:
        if items is not None:
            app.state.review_store = InMemoryReviewStore(items)
        return
    engine = fresh_engine(URL)
    app.state.org_settings = SqlOrgSettings(engine, SecretBox("test key"))
    app.state.audit = SqlAuditLog(engine)
    app.state.users = SqlUserStore(engine)
    app.state.jobs = SqlJobQueue(engine)
    if items is not None:
        store = SqlReviewStore(engine)
        for item in items:
            store.add_item(item)
        app.state.review_store = store

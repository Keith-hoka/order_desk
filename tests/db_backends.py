"""Database backends the SQL-store tests run against.

SQLite in memory always; a real Postgres too when TEST_DATABASE_URL names one,
so the same assertions prove both dialects.
"""

import os

from sqlalchemy import Engine

from order_desk.db.engine import make_engine
from order_desk.db.models import Base


def sql_urls() -> list[str]:
    urls = ["sqlite://"]
    if os.environ.get("TEST_DATABASE_URL"):
        urls.append(os.environ["TEST_DATABASE_URL"])
    return urls


def empty_engine(url: str) -> Engine:
    """An engine on a database with no tables at all."""
    engine = make_engine(url)
    if not url.startswith("sqlite"):
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP SCHEMA public CASCADE")
            conn.exec_driver_sql("CREATE SCHEMA public")
    return engine


def fresh_engine(url: str) -> Engine:
    """An engine on a database holding the current schema and no rows."""
    engine = empty_engine(url)
    Base.metadata.create_all(engine)
    return engine

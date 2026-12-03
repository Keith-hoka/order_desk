import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from db_backends import empty_engine, sql_urls
from sqlalchemy import inspect

from order_desk.db.migrate import upgrade
from order_desk.db.models import Base

TABLES = {
    "orgs",
    "users",
    "review_items",
    "org_settings",
    "usage",
    "audit_log",
    "jobs",
    "inbound_emails",
    "products",
    "customers",
    "aliases",
    "purchases",
    "orders",
    "export_batches",
}


@pytest.mark.parametrize("url", sql_urls())
def test_upgrade_creates_all_tables(url: str) -> None:
    engine = empty_engine(url)
    upgrade(engine)
    names = set(inspect(engine).get_table_names())
    assert names >= TABLES
    assert "alembic_version" in names


@pytest.mark.parametrize("url", sql_urls())
def test_upgrade_is_idempotent(url: str) -> None:
    engine = empty_engine(url)
    upgrade(engine)
    upgrade(engine)  # already at head: nothing to do, nothing to break
    assert set(inspect(engine).get_table_names()) >= TABLES


@pytest.mark.parametrize("url", sql_urls())
def test_models_match_migrations(url: str) -> None:
    """A model change without a migration fails here, not in production."""
    engine = empty_engine(url)
    upgrade(engine)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []

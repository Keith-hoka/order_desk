"""Alembic environment.

The app hands its own engine in through config.attributes; the alembic CLI
(`uv run alembic ...`) has none and builds one from DATABASE_URL.
"""

import os

from alembic import context

from order_desk.db.engine import make_engine
from order_desk.db.models import Base

target_metadata = Base.metadata


def run_migrations() -> None:
    engine = context.config.attributes.get("engine")
    if engine is None:
        engine = make_engine(os.environ["DATABASE_URL"])
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # SQLite cannot ALTER most things in place; batch mode rebuilds
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()


run_migrations()

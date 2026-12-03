"""Run the schema migrations.

The app calls upgrade() at startup unless DB_AUTO_MIGRATE=0; a multi-replica
deployment runs `python -m order_desk.db.migrate` once as a release step
instead, so replicas never race each other to migrate.
"""

from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine

from order_desk.db.engine import make_engine

MIGRATIONS = Path(__file__).parent / "migrations"


def upgrade(engine: Engine) -> None:
    """Bring the database behind `engine` to the latest schema."""
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    config.attributes["engine"] = engine
    command.upgrade(config, "head")


def main() -> None:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    upgrade(make_engine(url))
    print("database is at the latest schema")


if __name__ == "__main__":
    main()

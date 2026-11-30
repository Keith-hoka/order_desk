"""Move the pre-database files into the database named by DATABASE_URL.

Run it once, when switching an existing install to DATABASE_URL:

    DATABASE_URL=sqlite:///data/order_desk.db \\
    JWT_SECRET=$(grep '^JWT_SECRET=' .env | cut -d= -f2-) \\
    uv run python scripts/import_legacy_data.py

It only inserts rows the database does not hold yet, so nothing already there
is overwritten, and the source files are read, never changed. The Slack
webhook and the mailbox app password are encrypted with the key the API uses:
SETTINGS_ENCRYPTION_KEY, or JWT_SECRET when that is unset -- so run it with
the same value the API will run with.
"""

import argparse
from pathlib import Path

from order_desk.api.config import Settings
from order_desk.db.crypto import SecretBox
from order_desk.db.engine import make_engine
from order_desk.db.legacy_import import import_legacy
from order_desk.db.migrate import upgrade


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--queue", type=Path, default=Path("data/review_queue.json"))
    parser.add_argument("--settings", type=Path, default=Path("data/org_settings.json"))
    parser.add_argument("--users", type=Path, default=Path("web/users.db"))
    args = parser.parse_args()

    settings = Settings.from_env()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set")
    if not settings.encryption_key:
        raise SystemExit("set SETTINGS_ENCRYPTION_KEY or JWT_SECRET: org secrets are encrypted")

    sources = {"queue_json": args.queue, "settings_json": args.settings, "users_db": args.users}
    for path in sources.values():
        if not path.exists():
            print(f"skipping {path}: not found")

    engine = make_engine(settings.database_url)
    upgrade(engine)
    counts = import_legacy(
        engine,
        SecretBox(settings.encryption_key),
        **{name: path for name, path in sources.items() if path.exists()},
    )
    for table, count in counts.items():
        print(f"{table}: {count} imported")


if __name__ == "__main__":
    main()

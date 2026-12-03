"""Take one org's data out of the database: all of it, as a file, or for good.

    export DATABASE_URL=postgresql+psycopg://...
    uv run python scripts/org_data.py export --org org-1a2b3c4d org-1a2b3c4d.json
    uv run python scripts/org_data.py delete --org org-1a2b3c4d --yes

For the end of an engagement, or a customer asking what is held about them.
The export holds every row of every table for that org: orders, messages
with their attachments (base64), products, customers, members, the audit
trail. Credentials (password hashes, stored keys, tokens) are left out.
`delete` cannot be undone: export
first, and remember the backups still hold the org until they age out.
"""

import argparse
import json
import os
from pathlib import Path

from order_desk.db.engine import make_engine
from order_desk.db.retention import delete_org, export_org


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("what", choices=["export", "delete"])
    parser.add_argument("file", type=Path, nargs="?")
    parser.add_argument("--org", required=True)
    parser.add_argument("--yes", action="store_true", help="delete without asking again")
    args = parser.parse_args()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    engine = make_engine(url)

    if args.what == "export":
        if args.file is None:
            raise SystemExit("name the file to write")
        data = export_org(engine, args.org)
        args.file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print({table: len(rows) for table, rows in data.items() if rows})
        return
    if not args.yes:
        raise SystemExit(f"this deletes everything held for {args.org}; add --yes to do it")
    print({table: count for table, count in delete_org(engine, args.org).items() if count})


if __name__ == "__main__":
    main()

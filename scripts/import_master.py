"""Load an org's products, customers or past sales lines from a .xlsx or .csv
into the database.

    DATABASE_URL=sqlite:///data/order_desk.db \\
    uv run python scripts/import_master.py products --org org-1a2b3c4d products.xlsx

Upserts by code. Rows that cannot be used are listed with their reason.
--map field=Header overrides the automatic header match (fields: sku, name,
unit, moq, max_qty, price; code, name, emails, domains; customer, sku).
--deactivate-missing turns off products that are not in the file.

"purchases" reads a sales export (one row per line sold, with the customer
and the item code) as what each customer orders: it decides between variants
a customer does not tell apart. Import the customers first.
"""

import argparse
import os
from pathlib import Path

from order_desk.api.master_import import (
    parse_customers,
    parse_products,
    parse_purchases,
    table_of,
    teach_purchases,
)
from order_desk.db.engine import make_engine
from order_desk.db.master import SqlMasterStore
from order_desk.db.migrate import upgrade


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("what", choices=["products", "customers", "purchases"])
    parser.add_argument("file", type=Path)
    parser.add_argument("--org", required=True)
    parser.add_argument("--map", action="append", default=[], metavar="FIELD=HEADER")
    parser.add_argument("--deactivate-missing", action="store_true")
    args = parser.parse_args()

    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    engine = make_engine(url)
    upgrade(engine)
    master = SqlMasterStore(engine)
    mapping = dict(pair.split("=", 1) for pair in args.map)
    rows = table_of(args.file.name, args.file.read_bytes())

    if args.what == "products":
        products, rejected = parse_products(rows, mapping)
        master.upsert_products(args.org, products)
        print(f"products: {len(products)} imported")
        if args.deactivate_missing and products:
            gone = master.deactivate_missing(args.org, {p.sku for p in products})
            print(f"products: {gone} deactivated")
    elif args.what == "purchases":
        purchases, rejected = parse_purchases(rows, mapping)
        taught, unknown = teach_purchases(master, args.org, purchases)
        print(f"purchases: {taught} lines learned")
        for name in unknown:
            print(f"customer not in the master, skipped: {name}")
    else:
        customers, rejected = parse_customers(rows, mapping)
        master.upsert_customers(args.org, customers)
        print(f"customers: {len(customers)} imported")
    for reject in rejected:
        print(f"row {reject['row']}: {reject['reason']}")


if __name__ == "__main__":
    main()

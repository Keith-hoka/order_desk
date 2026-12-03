"""The first thing to run against a real Unleashed account (a free trial will do).

The connector was written from Unleashed's documentation and has only met a
stand-in. This says, in a minute, whether the real service agrees.

    export UNLEASHED_API_ID=... UNLEASHED_API_KEY=...     # Integration > Unleashed API Access
    uv run python scripts/erp_check.py                    # reads only
    uv run python scripts/erp_check.py --order CUSTOMERCODE PRODUCTCODE 3

--order writes ONE Parked (draft) sales order for that customer and product
and prints the number Unleashed gave it; run it twice to see that the second
run returns the same number. Delete the order in Unleashed afterwards. To
settle how Unleashed rounds half a cent, pick a product and quantity whose
line total times the tax rate ends in exactly half a cent (12.25 at 10%).
"""

import argparse
import os
import uuid

from order_desk.erp.unleashed import API_URL, UnleashedConnector


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--order", nargs=3, metavar=("CUSTOMER", "PRODUCT", "QUANTITY"))
    parser.add_argument("--order-id", default=f"CHECK-{uuid.uuid4().hex[:8].upper()}")
    args = parser.parse_args()
    api_id, key = os.environ.get("UNLEASHED_API_ID"), os.environ.get("UNLEASHED_API_KEY")
    if not api_id or not key:
        raise SystemExit("set UNLEASHED_API_ID and UNLEASHED_API_KEY")
    erp = UnleashedConnector(api_id, key, os.environ.get("UNLEASHED_API_URL", API_URL))

    print(erp.check())
    products, customers = erp.products(), erp.customers()
    print(f"products: {len(products)}; first: {products[:1]}")
    print(f"customers: {len(customers)}; first: {customers[:1]}")
    if args.order:
        customer, product, quantity = args.order
        order = {
            "order_id": args.order_id,
            "order_date": "2026-12-01",
            "customer_code": customer,
            "customer_po": "CONNECTION CHECK",
            "notes": "Connection check: delete this order.",
            "lines": [{"sku": product, "quantity": int(quantity)}],
        }
        print("order written, Unleashed's number:", erp.create_order(order))
        print("same order again returns:", erp.create_order(order))


if __name__ == "__main__":
    main()

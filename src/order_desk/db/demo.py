"""The demo's data on a database: the committed seed queue and the two
well-known demo accounts.

Only the reset script calls this. The app never seeds a real database on its
own -- an account with a public password belongs there only on request.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import Engine

from order_desk.api.master import seed_demo_master
from order_desk.api.review_store import item_from_dict
from order_desk.api.users import seed_demo_users
from order_desk.db.master import SqlMasterStore
from order_desk.db.review_store import SqlReviewStore
from order_desk.db.users import SqlUserStore


def reset_demo(engine: Engine, seed_json: Path) -> int:
    """Put every seed exception back to pristine and make sure the demo
    accounts and the demo org's product and customer master exist; return
    how many exceptions were restored.

    Items outside the seed -- live extractions, other orgs' queues -- are not
    touched, and neither is the audit trail: a reset is itself history.
    """
    store = SqlReviewStore(engine)
    seed = json.loads(seed_json.read_text(encoding="utf-8"))
    for record in seed:
        store.delete_item(record["id"])
        store.add_item(item_from_dict(record))
    seed_demo_users(SqlUserStore(engine))
    seed_demo_master(SqlMasterStore(engine))
    return len(seed)


ELECTRICAL_ORG = "org-demo-electrical"
ELECTRICAL_ADMIN = "demo-electrical@order-desk.test"


def reset_demo_electrical(engine: Engine, folder: Path) -> int:
    """Load the second demo org: an invented electrical wholesaler with its
    own products and customers and 36 orders in every format (PDF, scans,
    photos, Excel, Chinese chat screenshots), each with the message it came
    from, so the attachments open beside the fields. Returns the item count.

    The items are the model's reading from one recorded run (the seed file),
    so the demo needs no model call; they are resolved against the master
    when first listed.
    """
    import uuid

    from sqlalchemy import delete
    from sqlalchemy.orm import Session

    from order_desk.api.master_import import parse_customers, parse_products, table_of
    from order_desk.api.users import DEMO_PASSWORD_HASH, UserRecord
    from order_desk.db.models import InboundEmailRow, ReviewItemRow
    from order_desk.ingest.standardize import message_key

    master = SqlMasterStore(engine)
    products, _ = parse_products(table_of("products.csv", (folder / "products.csv").read_bytes()))
    customers, _ = parse_customers(
        table_of("customers.csv", (folder / "customers.csv").read_bytes())
    )
    master.upsert_products(ELECTRICAL_ORG, products)
    master.upsert_customers(ELECTRICAL_ORG, customers)

    with Session(engine) as session, session.begin():
        for table in (ReviewItemRow, InboundEmailRow):
            session.execute(delete(table).where(table.org_id == ELECTRICAL_ORG))
    seed = json.loads((folder / "review_queue.seed.json").read_text(encoding="utf-8"))
    store = SqlReviewStore(engine)
    with Session(engine) as session, session.begin():
        for record in seed:
            raw = (folder / "orders" / record.pop("message_file")).read_bytes()
            record["inbound_id"] = uuid.uuid4().hex
            session.add(
                InboundEmailRow(
                    id=record["inbound_id"],
                    org_id=ELECTRICAL_ORG,
                    message_id=message_key(raw),
                    source="demo",
                    raw=raw,
                )
            )
    for record in seed:
        store.add_item(item_from_dict(record))
    users = SqlUserStore(engine)
    if users.get(ELECTRICAL_ADMIN) is None:
        users.add(UserRecord(ELECTRICAL_ADMIN, ELECTRICAL_ORG, "admin"), DEMO_PASSWORD_HASH)
    return len(seed)

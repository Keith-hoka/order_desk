"""The demo's data on a database: the committed seed queue and the two
well-known demo accounts.

Only the reset script calls this. The app never seeds a real database on its
own -- an account with a public password belongs there only on request.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import Engine

from order_desk.api.review_store import item_from_dict
from order_desk.api.users import seed_demo_users
from order_desk.db.review_store import SqlReviewStore
from order_desk.db.users import SqlUserStore


def reset_demo(engine: Engine, seed_json: Path) -> int:
    """Put every seed exception back to pristine and make sure the demo
    accounts exist; return how many exceptions were restored.

    Items outside the seed -- live extractions, other orgs' queues -- are not
    touched, and neither is the audit trail: a reset is itself history.
    """
    store = SqlReviewStore(engine)
    seed = json.loads(seed_json.read_text(encoding="utf-8"))
    for record in seed:
        store.delete_item(record["id"])
        store.add_item(item_from_dict(record))
    seed_demo_users(SqlUserStore(engine))
    return len(seed)

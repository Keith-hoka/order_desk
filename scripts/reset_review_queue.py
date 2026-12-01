"""Reset the review queue to its pristine seed.

The working queue is rewritten on every review, so a demo dirties it. The seed
is version-controlled and never written to: 66 exceptions, all pending, exactly
as Phase 7's pipeline produced them.

Two modes, chosen the way the API chooses its stores:

- DATABASE_URL set: the 66 seed exceptions are put back to pristine in the
  database and the two demo accounts are created if absent. The second demo
  org (an electrical wholesaler: orders as PDFs, scans, photos, spreadsheets,
  chat screenshots) is loaded too, with its own admin account. Everything else in
  the database -- live extractions, other orgs, the audit trail -- is left
  alone.
- DATABASE_URL unset: the seed file is copied over data/review_queue.json.

The seed is committed rather than rebuilt because build_review_queue.py needs
the fine-tuned adapter on a GPU plus API keys -- its own docstring says "run
once; the API reads the result offline". Committing that one run's output is
what makes the repo clone-and-demo.

The seed carries no org_id: it predates tenancy. Every store's deserialiser
attributes it to the demo org on load, so the Phase 11 migration path runs
every time the seed is read, rather than being a one-off script.
"""

import os
import shutil
from pathlib import Path

from order_desk.db.demo import ELECTRICAL_ADMIN, reset_demo, reset_demo_electrical
from order_desk.db.engine import make_engine
from order_desk.db.migrate import upgrade

SEED = Path("data/review_queue.seed.json")
WORKING = Path("data/review_queue.json")
ELECTRICAL = Path("data/demo_electrical")


def main() -> None:
    if not SEED.exists():
        raise SystemExit(f"missing seed: {SEED}")
    url = os.environ.get("DATABASE_URL")
    if url:
        engine = make_engine(url)
        upgrade(engine)
        restored = reset_demo(engine, SEED)
        print(f"reset {restored} seed exceptions in the database; demo accounts are present")
        if ELECTRICAL.exists():
            loaded = reset_demo_electrical(engine, ELECTRICAL)
            print(f"loaded {loaded} orders for the electrical demo org ({ELECTRICAL_ADMIN})")
        return
    shutil.copyfile(SEED, WORKING)
    print(f"reset {WORKING} from {SEED} (66 pending exceptions)")


if __name__ == "__main__":
    main()

"""Run queued jobs as a process of their own: `python -m order_desk.worker`.

For deployments that scale the API and the workers separately; start the API
with WORKER_EMBEDDED=0 so it leaves the jobs to this process. The stores, the
extractor and the queue are wired exactly as the API wires them.
"""

from __future__ import annotations

import signal
import threading

from order_desk.api.app import create_app
from order_desk.api.config import Settings


def main() -> None:
    settings = Settings.from_env()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set: without a database the queue lives in the API")
    worker = create_app(settings).state.worker
    stop = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())
    print("worker started")
    worker.run_forever(stop)
    print("worker stopped")


if __name__ == "__main__":
    main()

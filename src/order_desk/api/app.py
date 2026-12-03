"""FastAPI application factory for the extraction service (Phase 4)."""

from __future__ import annotations

import os
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from order_desk.api.auth_routes import auth_router, members_router
from order_desk.api.billing import build_billing
from order_desk.api.config import Settings
from order_desk.api.erp_routes import erp_router, quality_router
from order_desk.api.export_routes import export_router
from order_desk.api.inbound_routes import inbound_router
from order_desk.api.job_routes import jobs_router
from order_desk.api.login_guard import MAX_FAILURES_PER_SOURCE, LoginGuard
from order_desk.api.observability import RequestContext, configure_logging, init_sentry
from order_desk.api.review_routes import dns_txt_lookup, org_router, review_router
from order_desk.api.routes import router
from order_desk.api.tracing import build_tracer
from order_desk.erp.base import connector_for
from order_desk.fulfillment.notify import build_notifier
from order_desk.jobs.handlers import build_handlers
from order_desk.jobs.worker import Worker


def _wire_database(app: FastAPI, settings: Settings) -> None:
    """Every store on one database (Phase 12).

    Refuses to start without key material: the org settings hold a mailbox
    password and a webhook URL, and a database must never receive those
    unencrypted.
    """
    from order_desk.db.audit_log import SqlAuditLog
    from order_desk.db.crypto import SecretBox
    from order_desk.db.engine import make_engine
    from order_desk.db.job_queue import SqlJobQueue
    from order_desk.db.master import SqlMasterStore
    from order_desk.db.metering import SqlMeteringStore
    from order_desk.db.migrate import upgrade
    from order_desk.db.org_settings import SqlOrgSettings
    from order_desk.db.orgs import SqlOrgStore
    from order_desk.db.review_store import SqlReviewStore
    from order_desk.db.users import SqlUserStore

    key = settings.encryption_key
    if not key:
        raise RuntimeError(
            "DATABASE_URL is set but neither SETTINGS_ENCRYPTION_KEY nor JWT_SECRET is: "
            "org secrets would be stored unencrypted"
        )
    engine = make_engine(settings.database_url)
    if settings.db_auto_migrate:
        upgrade(engine)
    app.state.db_engine = engine
    app.state.review_store = SqlReviewStore(engine)
    app.state.org_settings = SqlOrgSettings(engine, SecretBox(key))
    app.state.org_store = SqlOrgStore(engine)
    app.state.metering = SqlMeteringStore(engine)
    app.state.audit = SqlAuditLog(engine)
    app.state.jobs = SqlJobQueue(engine)
    # the demo org's master is seeded by the reset script, like its accounts
    app.state.master = SqlMasterStore(engine)
    # never demo-seeded: a well-known password does not belong in a real
    # database unless the demo reset script puts it there on request
    app.state.users = SqlUserStore(engine)


def _wire_file_stores(app: FastAPI, settings: Settings) -> None:
    """The pre-database stores: a file per concern, in-memory where unset."""
    from order_desk.api.audit_log import InMemoryAuditLog
    from order_desk.api.master import InMemoryMasterStore, seed_demo_master
    from order_desk.api.metering import InMemoryMeteringStore, SqliteMeteringStore
    from order_desk.api.org_settings import InMemoryOrgSettings, JsonOrgSettings
    from order_desk.api.orgs import InMemoryOrgStore, SqliteOrgStore
    from order_desk.api.users import InMemoryUserStore, seed_demo_users
    from order_desk.jobs.queue import InMemoryJobQueue

    if settings.metering_db_path:
        app.state.metering = SqliteMeteringStore(settings.metering_db_path)
    else:
        app.state.metering = InMemoryMeteringStore()
    if settings.org_db_path:
        app.state.org_store = SqliteOrgStore(settings.org_db_path)
    else:
        app.state.org_store = InMemoryOrgStore()
    if settings.review_queue_path:
        from order_desk.api.review_store import JsonReviewStore

        app.state.review_store = JsonReviewStore(settings.review_queue_path)
    else:
        app.state.review_store = None
    if settings.org_settings_path:
        app.state.org_settings = JsonOrgSettings(settings.org_settings_path)
    else:
        app.state.org_settings = InMemoryOrgSettings()
    app.state.audit = InMemoryAuditLog()
    # jobs do not outlive this process either: the no-database mode is a demo
    app.state.jobs = InMemoryJobQueue()
    app.state.master = InMemoryMasterStore()
    seed_demo_master(app.state.master)
    # accounts do not outlive this process, so the demo pair is always there
    app.state.users = InMemoryUserStore()
    seed_demo_users(app.state.users)


def _wire_rate_limiter(app: FastAPI, settings: Settings) -> None:
    if not settings.redis_url:
        app.state.rate_limiter = None
        return
    import redis as redis_lib

    from order_desk.api.rate_limit import RateLimiter, RedisCounter

    counter = RedisCounter(redis_lib.from_url(settings.redis_url))
    app.state.rate_limiter = RateLimiter(counter, settings.rate_limit_per_minute)


def _wire_extraction(app: FastAPI, settings: Settings) -> None:
    """The adapter client, and what runs live extraction.

    EXTRACTION_BACKEND=api: a model API reads the email and its attachments;
    it needs OPENAI_API_KEY and nothing else. Otherwise the fine-tuned adapter
    path, when both of its legs exist: the adapter endpoint (vLLM on Modal)
    and the prompted router (OpenAI)."""
    if settings.vllm_base_url:
        from order_desk.extract_client import VLLMExtractClient

        app.state.extract_client = VLLMExtractClient(
            settings.adapter_model, settings.vllm_base_url, api_key=settings.vllm_api_key
        )
    else:
        app.state.extract_client = None

    if settings.extraction_backend == "api":
        app.state.live_extractor = None
        if os.environ.get("OPENAI_API_KEY"):
            from order_desk.api.live_extract import ApiLiveExtractor
            from order_desk.extract_api.client import ApiExtractClient

            client = ApiExtractClient(settings.extraction_model)
            app.state.live_extractor = ApiLiveExtractor(client)
    elif settings.vllm_base_url and os.environ.get("OPENAI_API_KEY"):
        from order_desk.api.live_extract import LiveExtractor

        app.state.live_extractor = LiveExtractor(
            classifier_model=os.environ.get("CLASSIFIER_MODEL", "gpt-4o-mini"),
            adapter_model=settings.adapter_model,
            vllm_base_url=settings.vllm_base_url,
            vllm_api_key=settings.vllm_api_key,
        )
    else:
        app.state.live_extractor = None


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run queued jobs on a thread for as long as the API is up, unless a
    separate worker process does (WORKER_EMBEDDED=0)."""
    if not app.state.settings.worker_embedded:
        yield
        return
    stop = threading.Event()
    thread = threading.Thread(
        target=app.state.worker.run_forever, args=(stop,), name="job-worker", daemon=True
    )
    thread.start()
    yield
    stop.set()
    # a job still running is not waited for: it is reclaimed after the timeout
    thread.join(timeout=5)


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="order_desk extraction service", version="0.1.0", lifespan=_lifespan)
    app.include_router(router)
    app.include_router(review_router)
    app.include_router(org_router)
    app.include_router(auth_router)
    app.include_router(members_router)
    app.include_router(jobs_router)
    app.include_router(inbound_router)
    app.include_router(export_router)
    app.include_router(erp_router)
    app.include_router(quality_router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(RequestContext)
    settings = settings or Settings.from_env()
    configure_logging()
    init_sentry(settings.sentry_dsn)
    app.state.settings = settings
    app.state.jwt_secret = settings.jwt_secret
    app.state.jwt_secret_previous = settings.jwt_secret_previous
    if settings.database_url:
        _wire_database(app, settings)
    else:
        _wire_file_stores(app, settings)
    app.state.billing = build_billing(settings.stripe_api_key or None)
    _wire_rate_limiter(app, settings)
    app.state.tracer = build_tracer(
        settings.langfuse_public_key, settings.langfuse_secret_key, settings.langfuse_host
    )
    _wire_extraction(app, settings)
    file_sink = None
    if settings.erp_sink_path:
        from order_desk.fulfillment.erp import LocalOrderSink

        file_sink = LocalOrderSink(settings.erp_sink_path)
    app.state.orders = None
    if settings.database_url:
        # approved orders live in the database, where an export finds them;
        # the sink file is still written when one is configured
        from order_desk.db.orders import SqlOrderStore

        app.state.orders = SqlOrderStore(app.state.db_engine, also=file_sink)
    app.state.order_sink = app.state.orders or file_sink
    app.state.notifier = build_notifier(settings.slack_webhook_url or None)
    app.state.txt_lookup = dns_txt_lookup
    app.state.login_guard = LoginGuard()
    app.state.source_guard = LoginGuard(limit=MAX_FAILURES_PER_SOURCE)
    app.state.erp_connector = lambda connection: connector_for(connection, settings)
    hourly = None
    if settings.database_url and settings.retain_messages_days:
        from order_desk.db.retention import sweep

        def hourly() -> dict:
            return sweep(app.state.db_engine, settings.retain_messages_days)

    app.state.worker = Worker(app.state, build_handlers(app.state), hourly=hourly)
    return app


app = create_app()

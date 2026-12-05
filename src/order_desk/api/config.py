"""Service configuration from environment (Phase 4)."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    adapter_model: str
    vllm_base_url: str
    vllm_api_key: str
    jwt_secret: str
    redis_url: str = ""
    rate_limit_per_minute: int = 60
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = ""
    review_queue_path: str = ""
    erp_sink_path: str = ""
    slack_webhook_url: str = ""
    metering_db_path: str = ""
    org_db_path: str = ""
    stripe_api_key: str = ""
    imap_host: str = ""
    imap_username: str = ""
    imap_password: str = ""
    imap_mailbox: str = "INBOX"
    org_settings_path: str = ""
    # Phase 12: one database for every store. Set, it supersedes the *_path
    # file stores above; unset, they are wired exactly as before.
    database_url: str = ""
    settings_encryption_key: str = ""
    db_auto_migrate: bool = True
    # Phase 12.2: the API runs queued jobs on a thread of its own unless a
    # separate `python -m order_desk.worker` process does
    worker_embedded: bool = True
    # SIGNUP_OPEN=0 on a customer's host once their org exists
    signup_open: bool = True
    # Phase 12.3: where the outside world reaches this API; shapes the inbound
    # webhook URL an admin is shown. Unset, the request's own base URL is used.
    public_api_url: str = ""
    # Phase 12.4: unhandled errors go to Sentry when set
    sentry_dsn: str = ""
    # Phase 13.1: "api" reads the email and its attachments with a model API
    # (no adapter, no Modal); anything else keeps the fine-tuned adapter path
    extraction_backend: str = ""
    extraction_model: str = "gpt-6.1-terra"
    # how many of an org's approved orders are shown to the model as examples
    fewshot_max: int = 5
    fewshot_max_chars: int = 12000
    # days a decided order's message (and its attachments) is kept; 0: for good
    retain_messages_days: int = 0
    # the secret being retired: tokens signed with it stay valid until removed
    jwt_secret_previous: str = ""
    # how many messages an org may have read by the model in a calendar month;
    # past it a message waits in the queue to be keyed by hand. 0: no limit
    monthly_read_limit: int = 0
    # where the Unleashed connector sends its requests: the real service, or
    # scripts/mock_unleashed.py for a demo without an account
    unleashed_api_url: str = "https://api.unleashedsoftware.com"
    # the folder the backup service writes its dumps into; set, /ready also
    # answers for the backups
    backup_dir: str = ""
    # where the offsite service copies the dumps to; set, /ready expects the copies
    backup_remote: str = ""

    @property
    def encryption_key(self) -> str:
        """Key material for org secrets at rest: a dedicated key, else the JWT
        secret. Empty when neither is set."""
        return self.settings_encryption_key or self.jwt_secret

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            adapter_model=os.environ.get("ADAPTER_MODEL", "qwen3-4b-sft-full-r8"),
            vllm_base_url=os.environ.get("VLLM_BASE_URL", ""),
            vllm_api_key=os.environ.get("VLLM_API_KEY", "EMPTY"),
            jwt_secret=os.environ.get("JWT_SECRET", ""),
            redis_url=os.environ.get("REDIS_URL", ""),
            rate_limit_per_minute=int(os.environ.get("RATE_LIMIT_PER_MINUTE", "60")),
            langfuse_public_key=os.environ.get("LANGFUSE_PUBLIC_KEY", ""),
            langfuse_secret_key=os.environ.get("LANGFUSE_SECRET_KEY", ""),
            langfuse_host=os.environ.get("LANGFUSE_HOST", ""),
            review_queue_path=os.environ.get("REVIEW_QUEUE_PATH", ""),
            erp_sink_path=os.environ.get("ERP_SINK_PATH", ""),
            slack_webhook_url=os.environ.get("SLACK_WEBHOOK_URL", ""),
            metering_db_path=os.environ.get("METERING_DB_PATH", ""),
            org_db_path=os.environ.get("ORG_DB_PATH", ""),
            stripe_api_key=os.environ.get("STRIPE_API_KEY", ""),
            imap_host=os.environ.get("IMAP_HOST", ""),
            imap_username=os.environ.get("IMAP_USERNAME", ""),
            imap_password=os.environ.get("IMAP_PASSWORD", ""),
            imap_mailbox=os.environ.get("IMAP_MAILBOX", "INBOX"),
            org_settings_path=os.environ.get("ORG_SETTINGS_PATH", ""),
            database_url=os.environ.get("DATABASE_URL", ""),
            settings_encryption_key=os.environ.get("SETTINGS_ENCRYPTION_KEY", ""),
            db_auto_migrate=os.environ.get("DB_AUTO_MIGRATE", "1") != "0",
            worker_embedded=os.environ.get("WORKER_EMBEDDED", "1") != "0",
            signup_open=os.environ.get("SIGNUP_OPEN", "1") != "0",
            public_api_url=os.environ.get("PUBLIC_API_URL", ""),
            sentry_dsn=os.environ.get("SENTRY_DSN", ""),
            extraction_backend=os.environ.get("EXTRACTION_BACKEND", ""),
            extraction_model=os.environ.get("EXTRACTION_MODEL", "gpt-6.1-terra"),
            fewshot_max=int(os.environ.get("FEWSHOT_MAX", "5")),
            fewshot_max_chars=int(os.environ.get("FEWSHOT_MAX_CHARS", "12000")),
            jwt_secret_previous=os.environ.get("JWT_SECRET_PREVIOUS", ""),
            retain_messages_days=int(os.environ.get("RETAIN_MESSAGES_DAYS", "0")),
            monthly_read_limit=int(os.environ.get("MONTHLY_READ_LIMIT", "0")),
            unleashed_api_url=os.environ.get(
                "UNLEASHED_API_URL", "https://api.unleashedsoftware.com"
            ),
            backup_dir=os.environ.get("BACKUP_DIR", ""),
            backup_remote=os.environ.get("BACKUP_REMOTE", ""),
        )

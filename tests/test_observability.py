"""Logs a person can search, and a readiness probe that tells the truth."""

import io
import json
import os
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import sentry_sdk
import structlog
from builders import ADMIN, SECRET, FakeExtractor, auth
from fastapi.testclient import TestClient
from store_backend import install_stores

from order_desk.api import observability
from order_desk.api.app import create_app
from order_desk.api.config import Settings
from order_desk.jobs.queue import InMemoryJobQueue
from order_desk.jobs.worker import Worker


def _client(**settings):
    values = {"adapter_model": "x", "vllm_base_url": "", "vllm_api_key": "", "jwt_secret": SECRET}
    app = create_app(Settings(**{**values, **settings}))
    install_stores(app, [])
    app.state.live_extractor = FakeExtractor()
    logs = io.StringIO()
    observability.configure_logging(logs)
    return TestClient(app), logs


def _lines(logs: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in logs.getvalue().splitlines()]


def _request_line(logs) -> dict:
    return next(line for line in _lines(logs) if line["event"] == "request")


def test_each_request_is_one_json_line_naming_the_caller() -> None:
    client, logs = _client()

    client.get("/exceptions", headers=auth(ADMIN, org_id="org-a", sub="ann@a.test"))

    line = _request_line(logs)
    assert (line["method"], line["path"], line["status"]) == ("GET", "/exceptions", 200)
    assert (line["org_id"], line["actor"]) == ("org-a", "ann@a.test")
    assert line["request_id"] and "duration_ms" in line and "timestamp" in line


def test_a_supplied_request_id_is_kept_and_echoed() -> None:
    client, logs = _client()

    resp = client.get("/health", headers={"X-Request-ID": "trace-123.abc"})

    assert resp.headers["x-request-id"] == "trace-123.abc"
    assert _request_line(logs)["request_id"] == "trace-123.abc"


def test_a_hostile_request_id_is_replaced() -> None:
    client, logs = _client()

    resp = client.get("/health", headers={"X-Request-ID": 'x","actor":"root'})

    assert resp.headers["x-request-id"].isalnum()
    assert len(_lines(logs)) == 1
    assert "actor" not in _request_line(logs)


def test_a_request_without_a_valid_token_is_logged_without_a_caller() -> None:
    client, logs = _client()

    client.get("/exceptions", headers={"Authorization": "Bearer not-a-token"})

    line = _request_line(logs)
    assert line["status"] == 401
    assert "org_id" not in line and "actor" not in line


def test_the_caller_does_not_leak_into_the_next_request() -> None:
    client, logs = _client()
    client.get("/exceptions", headers=auth(org_id="org-a", sub="ann@a.test"))

    client.get("/health")

    assert "actor" not in _lines(logs)[-1]


def test_no_token_reaches_the_log() -> None:
    client, logs = _client()
    headers = auth(ADMIN)
    token = client.post("/org/inbound-token", headers=headers).json()["token"]

    client.post(
        f"/inbound/{token}",
        content=b"Subject: s\r\n\r\nbody",
        headers={"Content-Type": "message/rfc822"},
    )

    text = logs.getvalue()
    assert token not in text
    assert headers["Authorization"].removeprefix("Bearer ") not in text
    assert _lines(logs)[-1]["path"] == "/inbound/[token]"


def test_the_worker_logs_each_job_with_its_id() -> None:
    logs = io.StringIO()
    observability.configure_logging(logs)
    queue = InMemoryJobQueue()

    def bad(job):
        raise ValueError("boom")

    worker = Worker(SimpleNamespace(jobs=queue), {"ok": lambda job: {}, "bad": bad})
    good = queue.enqueue("org-a", "ok", {})
    queue.enqueue("org-b", "bad", {})
    worker.run_once()
    worker.run_once()

    done, failed = _lines(logs)
    assert (done["event"], done["job_id"], done["org_id"]) == ("job.succeeded", good.id, "org-a")
    assert (failed["event"], failed["org_id"], failed["error"]) == (
        "job.failed",
        "org-b",
        "ValueError: boom",
    )
    assert structlog.contextvars.get_contextvars() == {}


def test_sentry_stays_off_without_a_dsn() -> None:
    assert observability.init_sentry("") is False


class _CapturingTransport(sentry_sdk.transport.Transport):
    events: list = []

    def capture_envelope(self, envelope) -> None:
        for item in envelope.items:
            if item.type == "event":
                _CapturingTransport.events.append(item.payload.json)


def _captured_event() -> str:
    """Initialise the real SDK, raise with a secret in a local, and return
    the event it would have sent, as text."""
    _CapturingTransport.events.clear()
    assert observability.init_sentry("https://key@sentry.invalid/1", _CapturingTransport) is True
    try:
        # a local, as in the webhook route; joined so the source line that
        # Sentry quotes as context does not itself contain the value
        token = "-".join(["secret", "inbound", "token"])
        raise RuntimeError(f"boom {len(token)}")
    except RuntimeError as exc:
        sentry_sdk.capture_exception(exc)
    sentry_sdk.flush()
    try:
        return json.dumps(_CapturingTransport.events)
    finally:
        sentry_sdk.init()  # off again for the other tests


def test_sentry_starts_with_a_dsn_and_reports_the_error() -> None:
    assert "RuntimeError" in _captured_event()


def test_sentry_events_carry_no_local_variables() -> None:
    assert "secret-inbound-token" not in _captured_event()


def test_sentry_events_have_the_inbound_token_masked() -> None:
    event = {"request": {"url": "https://api.example.com/inbound/tok-123", "query_string": ""}}

    scrubbed = observability.scrub_event(event, {})

    assert scrubbed["request"]["url"] == "https://api.example.com/inbound/[token]"
    assert "tok-123" not in json.dumps(scrubbed)


def test_ready_reports_the_database_and_the_queue(tmp_path) -> None:
    client, _ = _client(database_url=f"sqlite:///{tmp_path / 'ready.db'}")
    client.app.state.extract_client = object()

    resp = client.get("/ready")

    assert resp.status_code == 200
    assert resp.json() == {"status": "ready", "checks": {"database": "ok", "queue": "ok"}}


def test_ready_without_a_database_checks_the_queue_only() -> None:
    client, _ = _client()
    client.app.state.extract_client = object()

    assert client.get("/ready").json()["checks"] == {"queue": "ok"}


def test_ready_is_503_when_the_queue_cannot_be_reached() -> None:
    client, _ = _client()
    client.app.state.extract_client = object()

    class Down:
        def stalled_since(self, patience):
            raise ConnectionError("database went away")

    client.app.state.jobs = Down()

    resp = client.get("/ready")

    assert resp.status_code == 503
    assert resp.json()["detail"]["checks"]["queue"] == "ConnectionError"


def test_ready_is_503_when_work_waits_and_no_worker_takes_it() -> None:
    client, _ = _client()
    client.app.state.extract_client = object()
    now = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
    queue = InMemoryJobQueue(lambda: now)
    queue.enqueue("org-a", "extract_email", {})
    client.app.state.jobs = queue
    assert client.get("/ready").status_code == 200

    now += timedelta(minutes=16)
    resp = client.get("/ready")

    assert resp.status_code == 503
    assert resp.json()["detail"]["checks"]["queue"] == "QueueStalled"


def _aged(path, age: timedelta) -> None:
    """An empty file last written `age` ago."""
    path.touch()
    then = time.time() - age.total_seconds()
    os.utime(path, (then, then))


def _ready(**settings):
    client, _ = _client(**settings)
    client.app.state.extract_client = object()
    return client.get("/ready")


def test_ready_reports_the_backups_where_dumps_are_kept(tmp_path) -> None:
    _aged(tmp_path / "order_desk-20261203T020000Z.dump", timedelta(hours=49))
    _aged(tmp_path / "order_desk-20261204T020000Z.dump", timedelta(hours=25))

    resp = _ready(backup_dir=str(tmp_path))

    assert resp.status_code == 200
    assert resp.json()["checks"] == {"queue": "ok", "backup": "ok"}


def test_ready_is_503_when_the_newest_dump_is_over_26_hours_old(tmp_path) -> None:
    _aged(tmp_path / "order_desk-20261204T020000Z.dump", timedelta(hours=27))

    resp = _ready(backup_dir=str(tmp_path))

    assert resp.status_code == 503
    assert resp.json()["detail"]["checks"] == {"queue": "ok", "backup": "BackupStale"}


def test_a_dump_still_being_written_is_not_a_backup_yet(tmp_path) -> None:
    _aged(tmp_path / "order_desk-20261205T020000Z.dump.part", timedelta(0))

    resp = _ready(backup_dir=str(tmp_path))

    assert resp.status_code == 503
    assert resp.json()["detail"]["checks"]["backup"] == "BackupStale"


REMOTE = "offsite:a-bucket/order-desk"


def test_ready_reports_the_copy_off_the_machine_when_one_is_set_up(tmp_path) -> None:
    _aged(tmp_path / "order_desk-20261205T020000Z.dump", timedelta(hours=1))
    _aged(tmp_path / ".offsite-ok", timedelta(hours=2))

    resp = _ready(backup_dir=str(tmp_path), backup_remote=REMOTE)

    assert resp.status_code == 200
    assert resp.json()["checks"] == {"queue": "ok", "backup": "ok", "offsite": "ok"}


def test_ready_is_503_when_no_copy_has_worked_for_three_hours(tmp_path) -> None:
    _aged(tmp_path / "order_desk-20261205T020000Z.dump", timedelta(hours=1))
    _aged(tmp_path / ".offsite-ok", timedelta(hours=4))

    resp = _ready(backup_dir=str(tmp_path), backup_remote=REMOTE)

    assert resp.status_code == 503
    checks = resp.json()["detail"]["checks"]
    assert checks == {"queue": "ok", "backup": "ok", "offsite": "OffsiteStale"}


def test_ready_is_503_when_a_copy_is_set_up_and_none_was_ever_made(tmp_path) -> None:
    _aged(tmp_path / "order_desk-20261205T020000Z.dump", timedelta(hours=1))

    resp = _ready(backup_dir=str(tmp_path), backup_remote=REMOTE)

    assert resp.status_code == 503
    assert resp.json()["detail"]["checks"]["offsite"] == "OffsiteStale"


def test_the_backup_folder_and_the_remote_come_from_the_environment(monkeypatch) -> None:
    # compose.prod.yml sets the first for the API; the second is the env file's own
    monkeypatch.setenv("BACKUP_DIR", "/backups")
    monkeypatch.setenv("BACKUP_REMOTE", REMOTE)

    settings = Settings.from_env()

    assert (settings.backup_dir, settings.backup_remote) == ("/backups", REMOTE)

"""What the worker does for each kind of job.

Handlers read their collaborators from `state` (the app's state in the API)
when they run, and are safe to run twice: an extraction's item id comes from
its job, so a job repeated after a crash finds its item instead of making a
second one, and a mailbox pull only queues messages not received before.
"""

from __future__ import annotations

from order_desk.ingest.source import ImapSource
from order_desk.ingest.standardize import message_key
from order_desk.jobs.queue import Job
from order_desk.jobs.worker import Handler

# each email costs one OpenAI and one Modal call; cap what one pull takes
INBOX_PULL_LIMIT = 10


def live_item_id(job_id: str) -> str:
    """The review item a job produces. Twelve hex digits, so it can neither
    collide in practice nor look like a seed id (EXC- plus four digits)."""
    return f"EXC-{job_id[:12].upper()}"


def stored_mailbox(state, org_id: str, which: str) -> tuple[str, str, str, str]:
    """(host, username, password, mailbox) of the org's mailbox or the
    server's, read now -- a job never carries credentials."""
    if which == "org":
        mb = state.org_settings.get_mailbox(org_id)
        found = (mb["host"], mb["address"], mb["password"], "INBOX")
    else:
        env = state.settings
        found = (env.imap_host, env.imap_username, env.imap_password, env.imap_mailbox)
    if not all(found[:3]):
        raise LookupError("no mailbox configured")
    return found


def build_handlers(state) -> dict[str, Handler]:
    def extract_email(job: Job) -> dict:
        item_id = live_item_id(job.id)
        if state.review_store.get_item(item_id) is not None:
            return {"item_id": item_id}  # an earlier run of this job got this far
        extractor = state.live_extractor
        if extractor is None:
            raise RuntimeError("live extraction not configured")
        payload = job.payload
        if "inbound_id" in payload:
            email = state.jobs.get_email(payload["inbound_id"])
            item, source = extractor.extract_raw(email.raw, item_id), email.source
        else:
            item = extractor.extract(payload["subject"], payload["body"], item_id)
            source = "paste"
        item.org_id = job.org_id
        state.review_store.add_item(item)
        state.audit.record(
            job.org_id, payload["actor"], "item.extracted", item.id, {"source": source}
        )
        return {"item_id": item.id}

    def pull_mailbox(job: Job) -> dict:
        actor = job.payload["actor"]
        host, username, password, mailbox = stored_mailbox(
            state, job.org_id, job.payload["mailbox"]
        )
        fetched = queued = 0
        # each message is stored as it arrives: fetching marks it seen
        for raw in ImapSource(host, username, password, mailbox=mailbox).fetch_raw(
            INBOX_PULL_LIMIT
        ):
            fetched += 1
            if state.jobs.enqueue_email(job.org_id, message_key(raw), "imap", raw, actor):
                queued += 1
        result = {"fetched": fetched, "queued": queued, "duplicates": fetched - queued}
        state.audit.record(
            job.org_id, actor, "mailbox.pulled", detail={"address": username, **result}
        )
        return result

    return {"extract_email": extract_email, "pull_mailbox": pull_mailbox}

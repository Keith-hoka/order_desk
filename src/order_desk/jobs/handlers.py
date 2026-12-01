"""What the worker does for each kind of job.

Handlers read their collaborators from `state` (the app's state in the API)
when they run, and are safe to run twice: an extraction's item id comes from
its job, so a job repeated after a crash finds its item instead of making a
second one, and a mailbox pull only queues messages not received before.
"""

from __future__ import annotations

from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.extract_api.client import Example
from order_desk.extract_api.prompt import message_text
from order_desk.flywheel.corrections import apply_edits
from order_desk.ingest.attachments import attachments_of, documents_of
from order_desk.ingest.source import ImapSource
from order_desk.ingest.standardize import message_key, standardize_email
from order_desk.jobs.queue import Job
from order_desk.jobs.worker import Handler
from order_desk.review.checks import ATTACHMENTS_NOT_READ, check, document_record, priority_of
from order_desk.review.priority import ReviewStatus
from order_desk.review.resolution import own_domains, resolve_item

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
    elif org_id == DEMO_ORG_ID:
        env = state.settings
        found = (env.imap_host, env.imap_username, env.imap_password, env.imap_mailbox)
    else:
        found = ("", "", "", "")  # the server's mailbox is the demo org's alone
    if not all(found[:3]):
        raise LookupError("no mailbox configured")
    return found


def _wants_examples(extractor) -> bool:
    """True for the API path, which reads documents and learns from examples."""
    return getattr(extractor, "wants_examples", False)


def _note_unread_attachments(item, raw: bytes) -> None:
    """The adapter reads the body only: say so on the item instead of leaving
    an order in an attachment to pass unnoticed."""
    documents = documents_of(raw)
    if not documents:
        return
    reason = "the adapter path reads the email body only"
    item.documents = [
        {**document_record(d), "status": "unread", "reason": reason} for d in documents
    ]
    note = check(ATTACHMENTS_NOT_READ, count=len(documents))
    item.checks = [*item.checks, note]
    item.priority += priority_of([note])


def org_examples(state, org_id: str) -> list[Example]:
    """The org's most recent approved orders, as the model would have seen
    each message and as a reviewer finally approved it. Only this org's: one
    customer's orders never teach another's."""
    settings = state.settings
    approved = [
        item
        for item in state.review_store.list_items(org_id)
        if item.status == ReviewStatus.APPROVED and item.inbound_id
    ]
    times = state.jobs.received_times([item.inbound_id for item in approved])
    recent = sorted(
        (item for item in approved if item.inbound_id in times),
        key=lambda item: times[item.inbound_id],
        reverse=True,
    )
    examples, used = [], 0
    for item in recent[: settings.fewshot_max]:  # only these few messages are loaded
        raw = state.jobs.get_email(item.inbound_id).raw
        std = standardize_email(raw)
        names = [f"[attachment {a.filename}]" for a in attachments_of(raw)]
        text = message_text(std.subject, std.body, names)
        if used + len(text) > settings.fewshot_max_chars:
            break
        used += len(text)
        examples.append(Example(text, apply_edits(item.extraction, item.edits)))
    return examples


def build_handlers(state) -> dict[str, Handler]:
    def extract_email(job: Job) -> dict:
        item_id = live_item_id(job.id)
        if state.review_store.get_item(item_id) is not None:
            return {"item_id": item_id}  # an earlier run of this job got this far
        extractor = state.live_extractor
        if extractor is None:
            raise RuntimeError("live extraction not configured")
        payload = job.payload
        own = own_domains(state, job.org_id)
        examples = (
            {"examples": org_examples(state, job.org_id)} if _wants_examples(extractor) else {}
        )
        if "inbound_id" in payload:
            email = state.jobs.get_email(payload["inbound_id"])
            if _wants_examples(extractor):
                item = extractor.extract_raw(email.raw, item_id, own_domains=own, **examples)
            else:
                item = extractor.extract_raw(email.raw, item_id)
                item.sender = standardize_email(email.raw).sender or None
                _note_unread_attachments(item, email.raw)
            item.inbound_id, source = email.id, email.source
        else:
            item = extractor.extract(payload["subject"], payload["body"], item_id, **examples)
            source = "paste"
        item.org_id = job.org_id
        resolve_item(item, state.master, own)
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

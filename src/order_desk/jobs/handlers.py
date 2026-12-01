"""What the worker does for each kind of job.

Handlers read their collaborators from `state` (the app's state in the API)
when they run, and are safe to run twice: an extraction's item id comes from
its job, so a job repeated after a crash finds its item instead of making a
second one, a mailbox pull only queues messages not received before, and an
order already written into the org's own system is not written again.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

from order_desk.api.tenancy import DEMO_ORG_ID
from order_desk.erp.base import ErpRejected
from order_desk.extract_api.client import Example
from order_desk.extract_api.prompt import message_text
from order_desk.flywheel.corrections import apply_edits
from order_desk.ingest.attachments import attachments_of, documents_of
from order_desk.ingest.source import ImapSource
from order_desk.ingest.standardize import message_key, standardize_email
from order_desk.jobs.queue import Job, PermanentFailure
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

    def connector(org_id: str):
        found = state.erp_connector(state.org_settings.get_erp(org_id))
        if found is None:
            raise PermanentFailure("no ERP connection is set up")
        return found

    def push_order(job: Job) -> dict:
        """Write one approved order into the org's own system, once. The
        reason a try failed stays on the order, where the export page shows
        it, until a later try succeeds."""
        order = state.orders.get(job.org_id, job.payload["order_id"])
        if order is None or order["erp_ref"]:
            return {"skipped": "already sent" if order else "no such order"}
        erp = connector(job.org_id)
        if not state.orders.start_send(order["order_id"]):
            return {"skipped": "no longer the order to send"}
        try:
            erp_ref = erp.create_order(order)
        except ErpRejected as exc:
            state.orders.mark_failed(order["order_id"], str(exc), refused=True)
            raise PermanentFailure(str(exc)) from exc
        except Exception as exc:
            state.orders.mark_failed(order["order_id"], f"{type(exc).__name__}: {exc}")
            raise
        state.orders.mark_sent(order["order_id"], erp_ref)
        state.audit.record(
            job.org_id, job.payload["actor"], "order.sent_to_erp", order["order_id"],
            {"erp_ref": erp_ref},
        )  # fmt: skip
        return {"erp_ref": erp_ref}

    def sync_master(job: Job) -> dict:
        """Bring the org's products and customers in from its own system.
        A product no longer there stops matching; a sender address learned
        from an approval is kept beside the ones the system lists."""
        erp, master = connector(job.org_id), state.master
        try:
            products, customers = erp.products(), erp.customers()
        except ErpRejected as exc:
            raise PermanentFailure(str(exc)) from exc
        if not products:  # an empty or wrong account must not switch the catalogue off
            raise PermanentFailure("the system returned no products: nothing was changed")
        kept = []
        for product in products:  # limits set by hand outlive a sync that knows none
            old = master.get_product(job.org_id, product.sku)
            moq = product.moq if product.moq is not None or old is None else old.moq
            kept.append(replace(product, moq=moq, max_qty=old.max_qty if old else None))
        master.upsert_products(job.org_id, kept)
        gone = master.deactivate_missing(job.org_id, {p.sku for p in products})
        # an address on several customers (a group's accounts mailbox) says
        # nothing about which of them is ordering
        counts = Counter(address for customer in customers for address in customer.senders)
        merged = []
        for customer in customers:
            known = master.get_customer(job.org_id, customer.code)
            own = [address for address in customer.senders if counts[address] == 1]
            senders = dict.fromkeys((*own, *(known.senders if known else ())))
            merged.append(replace(customer, senders=tuple(senders)))
        master.upsert_customers(job.org_id, merged)
        result = {"products": len(products), "customers": len(customers), "deactivated": gone}
        state.audit.record(
            job.org_id, job.payload["actor"], "master.synced_from_erp", detail=result
        )
        return result

    return {
        "extract_email": extract_email,
        "pull_mailbox": pull_mailbox,
        "push_order": push_order,
        "sync_master": sync_master,
    }

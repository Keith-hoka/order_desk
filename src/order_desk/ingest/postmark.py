"""Postmark's inbound webhook JSON as one raw RFC 822 message.

The pipeline reads raw messages, so a provider's parsed JSON is turned back
into one. When the payload carries the original (RawEmail) it is used as is;
otherwise the message is rebuilt from the parsed fields, keeping the headers
that matter downstream: Message-ID for dedup, and the reply headers the
standardiser uses to flag a reply, and its attachments.
"""

from __future__ import annotations

import base64
from email.message import EmailMessage

KEPT_HEADERS = ("message-id", "in-reply-to", "references")


def postmark_to_raw(payload: dict) -> bytes:
    """Raises ValueError when the payload is not an email: no RawEmail, and no
    sender with a body or an attachment."""
    raw_email = payload.get("RawEmail")
    # JSON text cannot carry 8-bit mail (GBK, Big5): such a RawEmail arrives
    # already damaged, so only a pure-ASCII one is the original
    if raw_email and raw_email.isascii():
        return raw_email.encode()
    text, html = payload.get("TextBody") or "", payload.get("HtmlBody") or ""
    attachments = payload.get("Attachments") or []
    if not payload.get("From") or not (text or html or attachments):
        raise ValueError("not an inbound email: it needs From and a body or an attachment")

    msg = EmailMessage()
    for field in ("From", "To", "Subject", "Date"):
        if payload.get(field):
            msg[field] = payload[field]
    for header in payload.get("Headers") or []:
        if header["Name"].lower() in KEPT_HEADERS:
            msg[header["Name"]] = header["Value"]
    if "Message-ID" not in msg and payload.get("MessageID"):
        # Postmark's own id: stable across its retries, so they still dedupe
        msg["Message-ID"] = f"<{payload['MessageID']}@postmark>"
    if text:
        msg.set_content(text)
        if html:
            msg.add_alternative(html, subtype="html")
    else:
        msg.set_content(html, subtype="html")  # empty when the order is all attachment
    for attachment in attachments:
        maintype, _, subtype = attachment["ContentType"].partition("/")
        if maintype in ("message", "multipart"):
            # the email library would re-parse these instead of keeping the bytes
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(
            base64.b64decode(attachment["Content"]),
            maintype=maintype,
            subtype=subtype,
            filename=attachment["Name"],
        )
    return msg.as_bytes()

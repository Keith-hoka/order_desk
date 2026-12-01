"""Standardize raw email into clean (subject, body) for the pipeline (Phase 6).

Real email is RFC 822/MIME -- headers, multipart, HTML, signatures, quoted
reply chains -- while the pipeline expects a clean (subject, body). This layer
parses the message, chooses a text body (text/plain preferred, else text/html
converted), strips signatures and quoted history, and preserves threading
metadata (In-Reply-To / References) without folding it into the body.

Threading policy (decision A): extraction uses the latest single message with
quoted history removed. Order conversations are incremental -- a reply may
carry only "50 boxes" while the product sits in an earlier message -- so a
reply-shaped message (short body, In-Reply-To present) is flagged with an ask
rather than silently extracted from partial context. The fine-tune was trained
on self-contained single emails; multi-turn aggregation is a known boundary,
surfaced as a reviewable exception, not faked.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from email.message import Message
from email.parser import BytesParser, Parser
from email.policy import default as default_policy
from email.utils import parsedate_to_datetime

REPLY_HISTORY_ASK = (
    "email is a reply; order details may be in the conversation history "
    "not included here -- review against the thread"
)

# Quoted-history markers: everything from these lines onward is prior context.
_QUOTE_MARKERS = [
    re.compile(r"^On .*wrote:$", re.MULTILINE),
    re.compile(r"^-+\s*Original Message\s*-+$", re.MULTILINE | re.IGNORECASE),
    re.compile(r"^_{5,}$", re.MULTILINE),
    re.compile(r"^From:.*$", re.MULTILINE),  # forwarded/quoted header block
]

# Signature markers: everything from these onward is a signature/footer.
_SIGNATURE_MARKERS = [
    re.compile(r"^-- $", re.MULTILINE),  # RFC 3676 signature delimiter
    re.compile(r"^Sent from my \w+", re.MULTILINE | re.IGNORECASE),
    re.compile(r"^Get Outlook for \w+", re.MULTILINE | re.IGNORECASE),
]


@dataclass
class Forwarded:
    """The message inside a forward: who really sent it, and what they wrote."""

    sender: str
    subject: str | None
    body: str


_FORWARD_MARKER = re.compile(
    r"^(?:-{2,}\s*(?:Forwarded message|Original Message|转发的邮件|轉寄的郵件|原始邮件|原始郵件)"
    r"\s*-{2,}"
    r"|Begin forwarded message:|_{5,})\s*$",
    re.MULTILINE | re.IGNORECASE,
)
# header names as mail clients write them in a forward, mapped to ours
_FORWARD_HEADERS = {
    "from": "from", "发件人": "from", "寄件者": "from", "寄件人": "from",
    "subject": "subject", "主题": "subject", "主旨": "subject",
    "date": "date", "sent": "date", "日期": "date", "发送时间": "date", "寄件日期": "date",
    "to": "to", "收件人": "to", "收件者": "to", "cc": "cc", "抄送": "cc", "副本": "cc",
}  # fmt: skip
_HEADER_LINE = re.compile(r"^([^\s:：]{1,12})\s*[:：]\s*(.*)$")


def _header_block(lines: list[str]) -> tuple[dict[str, str], int]:
    """The run of forward-header lines at the top of `lines`, and its length."""
    headers: dict[str, str] = {}
    taken = 0
    for line in lines:
        match = _HEADER_LINE.match(line.strip())
        name = _FORWARD_HEADERS.get(match.group(1).lower()) if match else None
        if name is None:
            break
        headers[name] = match.group(2).strip()
        taken += 1
    return headers, taken


def find_forwarded(raw_body: str) -> Forwarded | None:
    """The original message of a forward.

    Gmail and Apple Mail mark it with a line; Outlook writes only a block of
    From / Sent / To / Subject lines. So a marker is honoured when there is
    one, and otherwise the first block of at least two header lines that
    begins with the sender is taken as the start of the original -- one stray
    "From:" line in a signature is not a forward.
    """
    lines = raw_body.splitlines()
    marker = _FORWARD_MARKER.search(raw_body)
    starts = [raw_body[: marker.end()].count("\n") + 1] if marker else range(len(lines))
    for start in starts:
        while start < len(lines) and not lines[start].strip():
            start += 1
        headers, taken = _header_block(lines[start:])
        if "from" in headers and (marker or taken >= 2):
            body = "\n".join(lines[start + taken :]).strip()
            return Forwarded(headers["from"], headers.get("subject"), body)
    return None


@dataclass
class StandardizedEmail:
    subject: str
    body: str
    sender: str
    date: str
    in_reply_to: str | None = None
    references: list[str] = field(default_factory=list)
    is_reply: bool = False
    asks: list[str] = field(default_factory=list)
    forwarded: Forwarded | None = None


def _html_to_text(html: str) -> str:
    import html2text

    h = html2text.HTML2Text()
    h.ignore_links = True
    h.ignore_images = True
    h.body_width = 0  # no hard wrapping
    return h.handle(html)


def _extract_body(msg: Message) -> str:
    """Prefer text/plain; fall back to text/html converted to text. A text
    file sent as an attachment is a document, not the body."""
    plain: str | None = None
    html: str | None = None
    if msg.get_content_disposition() == "attachment":
        return ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_disposition() == "attachment":
                continue
            ctype = part.get_content_type()
            if ctype == "text/plain" and plain is None:
                plain = part.get_content()
            elif ctype == "text/html" and html is None:
                html = part.get_content()
    else:
        content = msg.get_content()
        if msg.get_content_type() == "text/html":
            html = content
        else:
            plain = content
    if plain is not None and plain.strip():
        return plain
    if html is not None:
        return _html_to_text(html)
    return ""


def _strip_at_first_marker(text: str, markers: list[re.Pattern[str]]) -> str:
    """Cut the text at the earliest marker match; keep everything before it."""
    cut = len(text)
    for pattern in markers:
        m = pattern.search(text)
        if m is not None:
            cut = min(cut, m.start())
    return text[:cut]


def _strip_quoted_lines(text: str) -> str:
    """Drop trailing block of '>' quoted lines."""
    lines = text.splitlines()
    # remove trailing quoted lines and the blank lines around them
    while lines and (lines[-1].startswith(">") or not lines[-1].strip()):
        lines.pop()
    return "\n".join(lines)


def clean_body(raw_body: str) -> str:
    """Remove quoted history and signature; normalize whitespace."""
    body = _strip_at_first_marker(raw_body, _QUOTE_MARKERS)
    body = _strip_at_first_marker(body, _SIGNATURE_MARKERS)
    body = _strip_quoted_lines(body)
    # collapse 3+ blank lines to one, trim
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return body


def parse_message(raw: str | bytes, headersonly: bool = False) -> Message:
    """Bytes are parsed as bytes, so each part is decoded in its own charset
    (a GBK body sent 8-bit is not UTF-8); text is parsed as it is."""
    if isinstance(raw, bytes):
        return BytesParser(policy=default_policy).parsebytes(raw, headersonly=headersonly)
    return Parser(policy=default_policy).parsestr(raw, headersonly=headersonly)


def standardize_email(raw: str | bytes) -> StandardizedEmail:
    """Parse a raw RFC 822 message into a StandardizedEmail."""
    msg = parse_message(raw)
    subject = str(msg.get("subject", "")).strip()
    sender = str(msg.get("from", "")).strip()
    date = str(msg.get("date", "")).strip()
    in_reply_to = msg.get("in-reply-to")
    in_reply_to = str(in_reply_to).strip() if in_reply_to else None
    refs_raw = msg.get("references")
    references = str(refs_raw).split() if refs_raw else []

    raw_body = _extract_body(msg)
    body = clean_body(raw_body)

    is_reply = in_reply_to is not None or subject.lower().startswith("re:")
    asks: list[str] = []
    # A reply with a short body likely relies on conversation history.
    if is_reply and len(body.split()) < 25:
        asks.append(REPLY_HISTORY_ASK)

    return StandardizedEmail(
        subject=subject,
        body=body,
        sender=sender,
        date=date,
        in_reply_to=in_reply_to,
        references=references,
        is_reply=is_reply,
        asks=asks,
        forwarded=find_forwarded(raw_body),
    )


def email_date(raw: bytes) -> date | None:
    """The day the sender wrote on the message, in the sender's timezone."""
    header = parse_message(raw, headersonly=True).get("date")
    try:
        return parsedate_to_datetime(str(header)).date() if header else None
    except ValueError:
        return None


MAX_MESSAGE_ID_CHARS = 255


def message_key(raw: str | bytes) -> str:
    """What makes two deliveries the same email: the Message-ID header, or a
    hash of the whole message when it has none (or an absurdly long one)."""
    message_id = str(parse_message(raw, headersonly=True).get("message-id", "")).strip()
    if message_id and len(message_id) <= MAX_MESSAGE_ID_CHARS:
        return message_id
    data = raw if isinstance(raw, bytes) else raw.encode()
    return "sha256:" + hashlib.sha256(data).hexdigest()

"""A prospect's past orders, from whatever they can hand over.

.eml files, an .mbox, or loose documents (a PDF, a photo, a spreadsheet):
one loose file is one message with that file attached. Anything else is
listed as skipped, with the reason, never ignored silently.
"""

from __future__ import annotations

import mailbox
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.message import EmailMessage
from pathlib import Path

from order_desk.ingest.attachments import sniff
from order_desk.ingest.standardize import email_date

READABLE = ("application/pdf", "image/", "text/csv", "spreadsheetml")


@dataclass(frozen=True)
class HistoryMessage:
    name: str
    raw: bytes
    date: date | None  # the email's Date, or a loose file's modified date


def _loose(path: Path, data: bytes) -> HistoryMessage:
    modified = datetime.fromtimestamp(path.stat().st_mtime, UTC)
    msg = EmailMessage()
    msg["Subject"] = path.name
    msg["Message-ID"] = f"<file-{path.name}-{len(data)}@history>"
    msg["Date"] = modified
    msg.set_content("")
    msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=path.name)
    return HistoryMessage(path.name, msg.as_bytes(), modified.date())


def _files(paths: list[Path]) -> list[Path]:
    found: list[Path] = []
    for path in paths:
        found += sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
    return found


def load_history(paths: list[Path]) -> tuple[list[HistoryMessage], list[dict]]:
    messages: list[HistoryMessage] = []
    skipped: list[dict] = []
    for path in _files(paths):
        suffix = path.suffix.lower()
        if suffix == ".eml":
            raw = path.read_bytes()
            messages.append(HistoryMessage(path.name, raw, email_date(raw)))
        elif suffix == ".mbox":
            for n, message in enumerate(mailbox.mbox(path)):
                raw = message.as_bytes()
                messages.append(HistoryMessage(f"{path.name}#{n + 1}", raw, email_date(raw)))
        else:
            data = path.read_bytes()
            if any(kind in sniff(data, path.name) for kind in READABLE):
                messages.append(_loose(path, data))
            else:
                reason = "not an email or a readable document"
                skipped.append({"file": path.name, "reason": reason})
    return messages, skipped

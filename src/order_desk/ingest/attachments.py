"""Attachments of a stored message, and what the model is given of each.

An order often lives only in an attachment: a PDF purchase order, a scan, a
photo of a handwritten note, a spreadsheet. Each attachment becomes a
Document: read (sent to the model as a file, an image or a text table),
truncated (read up to a cap, and saying so) or unread (with the reason).
Nothing is dropped silently.

Attachments are untrusted. Their type is decided from their bytes, never from
the filename or the declared content type, and only the listed kinds are read.
"""

from __future__ import annotations

import csv
import io
import itertools
import zipfile
from dataclasses import dataclass
from email.message import Message

from order_desk.ingest.standardize import parse_message

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 10
MAX_TABLE_ROWS = 500
MAX_TEXT_CHARS = 100_000
# smaller inline images are signature logos and tracking pixels, not orders
MIN_INLINE_IMAGE_BYTES = 20 * 1024

PDF = "application/pdf"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV = "text/csv"
TEXT = "text/plain"
UNKNOWN = "application/octet-stream"
IMAGES = {
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"GIF87a": "image/gif",
    b"GIF89a": "image/gif",
}
# utf-8-sig also reads plain UTF-8, and drops the BOM Excel writes. GBK and
# Big5 overlap, so without a declared charset this order is a guess: a sender
# that declares one is read in it.
TEXT_CHARSETS = ("utf-8-sig", "gbk", "big5")


@dataclass(frozen=True)
class Attachment:
    filename: str
    media_type: str  # sniffed from the bytes
    data: bytes
    inline: bool
    charset: str | None = None  # declared by the sender, for a text part


@dataclass(frozen=True)
class Document:
    index: int  # position among the message's attachments
    filename: str
    media_type: str
    size: int
    status: str  # "read" | "truncated" | "unread"
    reason: str | None
    kind: str | None  # "pdf" | "image" | "text"; None when unread
    data: bytes | None  # what is sent: PDF or image bytes, or UTF-8 text


def decode_text(data: bytes, declared: str | None = None) -> str | None:
    """The text: in the charset the sender declared, else tried in the
    charsets our senders use; None when it is not text at all."""
    if b"\x00" in data:
        return None
    for charset in ([declared] if declared else []) + list(TEXT_CHARSETS):
        try:
            return data.decode(charset)
        except (UnicodeDecodeError, LookupError):
            continue
    return None


def _is_workbook(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return "xl/workbook.xml" in archive.namelist()
    except zipfile.BadZipFile:
        return False


def sniff(data: bytes, filename: str) -> str:
    """The media type the bytes actually are."""
    if data.startswith(b"%PDF-"):
        return PDF
    for magic, media_type in IMAGES.items():
        if data.startswith(magic):
            return media_type
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"PK\x03\x04"):
        return XLSX if _is_workbook(data) else UNKNOWN
    if decode_text(data) is None:
        return UNKNOWN
    return CSV if filename.lower().endswith(".csv") else TEXT


def _is_attachment(part: Message) -> bool:
    if part.is_multipart():
        return False
    disposition = part.get_content_disposition()
    if disposition == "attachment" or part.get_filename():
        return True
    # an inline image has no filename requirement; body text is not a file
    return disposition == "inline" and part.get_content_maintype() != "text"


def attachments_of(raw: bytes) -> list[Attachment]:
    found = []
    for part in parse_message(raw).walk():
        if not _is_attachment(part):
            continue
        data = part.get_payload(decode=True) or b""
        filename = part.get_filename() or f"attachment-{len(found) + 1}"
        inline = part.get_content_disposition() == "inline"
        charset = part.get_content_charset() if part.get_content_maintype() == "text" else None
        found.append(Attachment(filename, sniff(data, filename), data, inline, charset))
    return found


def attachment_at(raw: bytes, index: int) -> Attachment | None:
    found = attachments_of(raw)
    return found[index] if 0 <= index < len(found) else None


def table_rows(attachment: Attachment, limit: int = MAX_TABLE_ROWS + 1) -> list[list[str]]:
    """The cells of a spreadsheet's first sheet, or of a CSV, as text: at most
    `limit` rows, read lazily, so a huge sheet costs no more than a small one.
    One row past the cap is what tells the caller there was more."""
    if attachment.media_type == XLSX:
        import openpyxl

        book = openpyxl.load_workbook(io.BytesIO(attachment.data), read_only=True, data_only=True)
        rows = book.worksheets[0].iter_rows(values_only=True)
        return [
            ["" if cell is None else str(cell) for cell in row]
            for row in itertools.islice(rows, limit)
        ]
    text = decode_text(attachment.data, attachment.charset) or ""
    return list(itertools.islice(csv.reader(io.StringIO(text)), limit))


def _first_pages(data: bytes) -> tuple[bytes, int]:
    """The PDF cut to its first MAX_PDF_PAGES pages, and how many it had."""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(data))
    total = len(reader.pages)
    if total <= MAX_PDF_PAGES:
        return data, total
    writer = PdfWriter()
    for page in reader.pages[:MAX_PDF_PAGES]:
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), total


def _read(attachment: Attachment) -> tuple[str, str | None, str | None, bytes | None]:
    """(status, reason, kind, data) for one attachment."""
    data, media_type = attachment.data, attachment.media_type
    if len(data) > MAX_FILE_BYTES:
        return "unread", "over 10 MB", None, None
    if media_type.startswith("image/"):
        if attachment.inline and len(data) < MIN_INLINE_IMAGE_BYTES:
            return "unread", "inline image, likely a logo", None, None
        return "read", None, "image", data
    if media_type == PDF:
        try:
            cut, total = _first_pages(data)
        except Exception:  # pypdf raises many kinds for a file that is not a PDF
            return "unread", "could not be opened", None, None
        if total > MAX_PDF_PAGES:
            reason = f"only the first {MAX_PDF_PAGES} of {total} pages were read"
            return "truncated", reason, "pdf", cut
        return "read", None, "pdf", cut
    if media_type in (XLSX, CSV):
        try:
            rows = table_rows(attachment)
        except Exception:  # openpyxl raises many kinds for a file that is not a workbook
            return "unread", "could not be opened", None, None
        text = "\n".join("\t".join(row) for row in rows[:MAX_TABLE_ROWS]).encode()
        if len(rows) > MAX_TABLE_ROWS:
            return "truncated", f"only the first {MAX_TABLE_ROWS} rows were read", "text", text
        return "read", None, "text", text
    if media_type == TEXT:
        text = decode_text(data, attachment.charset) or ""
        if text.lstrip().startswith("<"):
            return "unread", "unsupported type (markup)", None, None
        if len(text) > MAX_TEXT_CHARS:
            reason = f"only the first {MAX_TEXT_CHARS} characters were read"
            return "truncated", reason, "text", text[:MAX_TEXT_CHARS].encode()
        return "read", None, "text", text.encode()
    return "unread", "unsupported type", None, None


def documents_of(raw: bytes) -> list[Document]:
    documents = []
    for index, attachment in enumerate(attachments_of(raw)):
        status, reason, kind, data = _read(attachment)
        documents.append(
            Document(
                index=index,
                filename=attachment.filename,
                media_type=attachment.media_type,
                size=len(attachment.data),
                status=status,
                reason=reason,
                kind=kind,
                data=data,
            )
        )
    return documents

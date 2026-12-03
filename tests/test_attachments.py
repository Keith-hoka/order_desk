"""Attachments out of a stored message, and what the model is given of them."""

import io
from email.message import EmailMessage

import openpyxl
import pytest
from fpdf import FPDF
from PIL import Image
from pypdf import PdfReader

from order_desk.ingest.attachments import (
    MAX_FILE_BYTES,
    MAX_PDF_PAGES,
    MAX_TABLE_ROWS,
    attachment_at,
    attachments_of,
    documents_of,
    sniff,
    table_rows,
)


def pdf_bytes(pages: int = 1) -> bytes:
    pdf = FPDF()
    pdf.set_font("helvetica", size=12)
    for n in range(pages):
        pdf.add_page()
        pdf.cell(text=f"Purchase order page {n + 1}")
    return bytes(pdf.output())


def png_bytes(size: int = 400) -> bytes:
    out = io.BytesIO()
    # noise, so the file is well over the logo threshold
    Image.effect_noise((size, size), 80).save(out, format="PNG")
    return out.getvalue()


def xlsx_bytes(rows: int = 3) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["SKU", "Qty"])
    for n in range(rows):
        sheet.append([f"SKU-{n}", n + 1])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def message(*files: tuple[str, bytes], inline: bool = False) -> bytes:
    msg = EmailMessage()
    msg["Subject"] = "order"
    msg["From"] = "buyer@customer.test"
    msg.set_content("see attached")
    for name, data in files:
        msg.add_attachment(
            data,
            maintype="application",
            subtype="octet-stream",
            filename=name,
            disposition="inline" if inline else "attachment",
        )
    return msg.as_bytes()


@pytest.mark.parametrize(
    ("data", "name", "expected"),
    [
        (pdf_bytes(), "po.pdf", "application/pdf"),
        (png_bytes(), "photo.png", "image/png"),
        (b"\xff\xd8\xff\xe0 jpeg", "scan.jpg", "image/jpeg"),
        (b"GIF89a....", "x.gif", "image/gif"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "x.webp", "image/webp"),
        (
            xlsx_bytes(),
            "form.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        (b"sku,qty\nA-1,5\n", "order.csv", "text/csv"),
        ("请发 20 箱".encode("gbk"), "note.txt", "text/plain"),
        (b"plain words", "note.txt", "text/plain"),
        (b"\x00\x01\x02\xfe\xff binary", "data.bin", "application/octet-stream"),
    ],
)
def test_the_type_comes_from_the_bytes(data, name, expected) -> None:
    assert sniff(data, name) == expected


def test_a_mislabelled_file_is_not_taken_at_its_word() -> None:
    assert sniff(b"<html><script>alert(1)</script></html>", "invoice.pdf") == "text/plain"
    assert sniff(png_bytes(), "order.pdf") == "image/png"


def test_attachments_come_back_byte_for_byte() -> None:
    pdf, png = pdf_bytes(), png_bytes()

    found = attachments_of(message(("po.pdf", pdf), ("photo.png", png)))

    assert [(a.filename, a.media_type, a.inline) for a in found] == [
        ("po.pdf", "application/pdf", False),
        ("photo.png", "image/png", False),
    ]
    assert (found[0].data, found[1].data) == (pdf, png)


def test_attachment_at_finds_one_by_position() -> None:
    raw = message(("po.pdf", pdf_bytes()), ("form.xlsx", xlsx_bytes()))

    assert attachment_at(raw, 1).filename == "form.xlsx"
    assert attachment_at(raw, 2) is None


def test_readable_files_become_documents() -> None:
    docs = documents_of(message(("po.pdf", pdf_bytes()), ("p.png", png_bytes())))

    assert [(d.index, d.status, d.kind) for d in docs] == [(0, "read", "pdf"), (1, "read", "image")]
    assert docs[0].data.startswith(b"%PDF-")


def test_a_spreadsheet_becomes_a_text_table() -> None:
    (doc,) = documents_of(message(("form.xlsx", xlsx_bytes(3))))

    assert (doc.status, doc.kind) == ("read", "text")
    assert doc.data.decode().splitlines()[:2] == ["SKU\tQty", "SKU-0\t1"]


def test_a_gbk_text_file_is_read_in_its_charset() -> None:
    (doc,) = documents_of(message(("note.txt", "请发 20 箱胶带".encode("gbk"))))

    assert doc.data.decode() == "请发 20 箱胶带"


def test_a_long_pdf_is_cut_to_its_first_pages_and_says_so() -> None:
    (doc,) = documents_of(message(("long.pdf", pdf_bytes(MAX_PDF_PAGES + 2))))

    assert doc.status == "truncated"
    assert doc.reason == f"only the first {MAX_PDF_PAGES} of {MAX_PDF_PAGES + 2} pages were read"
    assert len(PdfReader(io.BytesIO(doc.data)).pages) == MAX_PDF_PAGES


def test_a_long_table_is_cut_and_says_so() -> None:
    csv = "sku,qty\n" + "".join(f"A-{n},1\n" for n in range(MAX_TABLE_ROWS + 50))

    (doc,) = documents_of(message(("big.csv", csv.encode())))

    assert doc.status == "truncated"
    assert str(MAX_TABLE_ROWS) in doc.reason
    assert len(doc.data.decode().splitlines()) == MAX_TABLE_ROWS


@pytest.mark.parametrize(
    ("name", "data", "reason"),
    [
        ("huge.pdf", b"%PDF-" + b"0" * MAX_FILE_BYTES, "over 10 MB"),
        ("order.docx", b"PK\x03\x04 not a workbook", "unsupported type"),
        ("data.bin", b"\x00\x01\x02\xfe\xff", "unsupported type"),
        ("broken.pdf", b"%PDF-1.7 this is not really a pdf", "could not be opened"),
    ],
)
def test_what_cannot_be_read_is_named_with_the_reason(name, data, reason) -> None:
    (doc,) = documents_of(message((name, data)))

    assert (doc.status, doc.kind, doc.data) == ("unread", None, None)
    assert reason in doc.reason
    assert doc.filename == name


def test_a_small_inline_image_is_taken_for_a_logo() -> None:
    (doc,) = documents_of(message(("logo.png", png_bytes(16)), inline=True))

    assert doc.status == "unread"
    assert "logo" in doc.reason


def test_a_large_inline_image_is_content() -> None:
    (doc,) = documents_of(message(("screenshot.png", png_bytes()), inline=True))

    assert doc.status == "read"


def test_table_rows_of_a_spreadsheet_and_a_csv() -> None:
    xlsx, csv = attachments_of(message(("f.xlsx", xlsx_bytes(1)), ("o.csv", b"a,b\n1,2\n")))

    assert table_rows(xlsx) == [["SKU", "Qty"], ["SKU-0", "1"]]
    assert table_rows(csv) == [["a", "b"], ["1", "2"]]


def test_a_message_without_attachments_has_no_documents() -> None:
    assert documents_of(b"Subject: s\r\n\r\njust text") == []


def test_a_huge_sheet_is_read_only_up_to_the_cap() -> None:
    """The cap must bound the work, not just the output: a sheet is not
    materialised whole before it is cut."""
    csv = "sku,qty\n" + "A-1,1\n" * 200_000

    (doc,) = documents_of(message(("big.csv", csv.encode())))

    assert doc.status == "truncated"
    assert doc.reason == f"only the first {MAX_TABLE_ROWS} rows were read"
    assert (
        len(table_rows(attachments_of(message(("big.csv", csv.encode())))[0])) == MAX_TABLE_ROWS + 1
    )


def test_a_broken_workbook_is_named_not_fatal() -> None:
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("xl/workbook.xml", "<not really a workbook")

    (doc,) = documents_of(message(("broken.xlsx", out.getvalue())))

    assert (doc.status, doc.reason) == ("unread", "could not be opened")


def test_a_text_attachment_is_read_in_its_declared_charset() -> None:
    """Big5 bytes also decode as GBK, into nonsense; the charset the sender
    declared settles it."""
    msg = EmailMessage()
    msg["Subject"] = "order"
    msg.set_content("see attached")
    msg.add_attachment("訂單 數量 20 箱".encode("big5"), maintype="text", subtype="plain",
                       filename="order.txt", params={"charset": "big5"})  # fmt: skip

    (doc,) = documents_of(msg.as_bytes())

    assert doc.data.decode() == "訂單 數量 20 箱"


def test_a_csv_saved_by_excel_with_a_bom_reads_cleanly() -> None:
    (attachment,) = attachments_of(message(("p.csv", "﻿SKU,Name\nA-1,Tape\n".encode())))

    assert table_rows(attachment)[0] == ["SKU", "Name"]


def test_a_very_long_text_file_is_cut_and_says_so() -> None:
    from order_desk.ingest.attachments import MAX_TEXT_CHARS

    (doc,) = documents_of(message(("notes.txt", b"word " * 100_000)))

    assert doc.status == "truncated"
    assert len(doc.data.decode()) == MAX_TEXT_CHARS

"""Postmark's inbound JSON becomes one raw message the pipeline can read."""

import pytest

from order_desk.ingest.postmark import postmark_to_raw
from order_desk.ingest.standardize import message_key, standardize_email

PAYLOAD = {
    "From": "buyer@customer.test",
    "To": "orders@desk.test",
    "Subject": "tape order",
    "MessageID": "883953f4-6105-42a2-a16a-77a8eac79483",
    "Date": "Thu, 5 Nov 2026 16:33:54 -0500",
    "TextBody": "Please send 20 rolls of tape to our Botany warehouse this week.",
    "HtmlBody": "",
    "Headers": [{"Name": "X-Spam-Status", "Value": "No"}],
}


def test_raw_email_is_used_as_is() -> None:
    raw = "Subject: raw\r\nMessage-ID: <r1@x>\r\n\r\nbody"
    assert postmark_to_raw({**PAYLOAD, "RawEmail": raw}) == raw.encode()


def test_message_is_rebuilt_from_the_parsed_fields() -> None:
    std = standardize_email(postmark_to_raw(PAYLOAD))

    assert (std.subject, std.sender) == ("tape order", "buyer@customer.test")
    assert "20 rolls of tape" in std.body


def test_html_only_message_keeps_its_body() -> None:
    payload = {**PAYLOAD, "TextBody": "", "HtmlBody": "<p>Please send <b>20 rolls</b></p>"}

    assert "20 rolls" in standardize_email(postmark_to_raw(payload)).body


def test_message_id_header_is_kept() -> None:
    headers = [{"Name": "Message-ID", "Value": "<orig-1@customer.test>"}]

    assert message_key(postmark_to_raw({**PAYLOAD, "Headers": headers})) == "<orig-1@customer.test>"


def test_reply_headers_are_kept() -> None:
    headers = [{"Name": "In-Reply-To", "Value": "<earlier@desk.test>"}]

    std = standardize_email(postmark_to_raw({**PAYLOAD, "Headers": headers}))

    assert std.is_reply
    assert std.in_reply_to == "<earlier@desk.test>"


def test_postmark_id_stands_in_for_a_missing_message_id() -> None:
    key = message_key(postmark_to_raw(PAYLOAD))

    assert key == "<883953f4-6105-42a2-a16a-77a8eac79483@postmark>"
    assert key == message_key(postmark_to_raw(PAYLOAD))  # a retry dedupes


@pytest.mark.parametrize(
    "payload",
    [{}, {"From": "a@b.test"}, {"TextBody": "hello"}, {"From": "a@b.test", "TextBody": ""}],
)
def test_payload_without_sender_or_body_is_rejected(payload) -> None:
    with pytest.raises(ValueError):
        postmark_to_raw(payload)


def test_attachments_are_kept_byte_for_byte() -> None:
    import base64
    from email import message_from_bytes
    from email.policy import default

    pdf = b"%PDF-1.7\n\x00\xff binary order form"
    attachment = {
        "Name": "order.pdf",
        "Content": base64.b64encode(pdf).decode(),
        "ContentType": "application/pdf",
        "ContentLength": len(pdf),
    }

    raw = postmark_to_raw({**PAYLOAD, "Attachments": [attachment]})
    msg = message_from_bytes(raw, policy=default)

    (part,) = list(msg.iter_attachments())
    assert (part.get_filename(), part.get_content_type()) == ("order.pdf", "application/pdf")
    assert part.get_content() == pdf
    assert "20 rolls of tape" in standardize_email(msg.as_bytes()).body


def test_a_raw_email_that_json_could_not_carry_is_rebuilt_from_the_parsed_fields() -> None:
    """JSON text cannot hold GBK bytes: a RawEmail of 8-bit mail arrives
    already damaged, while TextBody was decoded properly by the provider."""
    damaged = "Subject: order\r\n\r\n\ufffd\ufffd\ufffd 20"
    payload = {**PAYLOAD, "RawEmail": damaged, "TextBody": "请发 20 箱胶带"}

    assert "请发 20 箱胶带" in standardize_email(postmark_to_raw(payload)).body


def test_a_forwarded_message_attachment_keeps_its_bytes() -> None:
    import base64
    from email import message_from_bytes
    from email.policy import default

    forwarded = b"Subject: original order\r\n\r\n" + "请发 20 箱".encode("gbk")
    attachment = {
        "Name": "order.eml",
        "Content": base64.b64encode(forwarded).decode(),
        "ContentType": "message/rfc822",
    }

    raw = postmark_to_raw({**PAYLOAD, "Attachments": [attachment]})

    (part,) = list(message_from_bytes(raw, policy=default).iter_attachments())
    assert part.get_payload(decode=True) == forwarded


def test_emails_without_any_message_id_do_not_share_a_key() -> None:
    first = {k: v for k, v in PAYLOAD.items() if k != "MessageID"}
    second = {**first, "TextBody": "A different order entirely."}

    assert message_key(postmark_to_raw(first)) != message_key(postmark_to_raw(second))


def test_an_attachment_only_email_is_an_email() -> None:
    """The order is in the PDF; the body is empty."""
    import base64

    attachment = {
        "Name": "po.pdf",
        "Content": base64.b64encode(b"%PDF-1.7 order").decode(),
        "ContentType": "application/pdf",
    }
    payload = {**PAYLOAD, "TextBody": "", "HtmlBody": "", "Attachments": [attachment]}

    raw = postmark_to_raw(payload)

    assert b"po.pdf" in raw
    assert standardize_email(raw).body == ""

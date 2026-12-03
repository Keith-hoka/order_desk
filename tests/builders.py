"""Builders shared by the Phase 12 API tests."""

from fastapi.testclient import TestClient
from store_backend import install_stores

from order_desk.api.app import create_app
from order_desk.api.auth import issue_token
from order_desk.api.config import Settings
from order_desk.fulfillment.erp import OrderReceipt
from order_desk.fulfillment.notify import MockNotifier
from order_desk.review.priority import ReviewItem

SECRET = "phase12-test-secret-32-bytes-long-ok!"
ADMIN = ["extract:write", "review:read", "review:write", "org:admin"]
REVIEWER = ["extract:write", "review:read", "review:write"]
SERVICE = ["auth:service"]


def order_item(
    item_id: str, product: str = "small carton", qty: int | None = 50, org_id: str = "org-a"
) -> ReviewItem:
    """A complete, approvable order (every required field present)."""
    return ReviewItem(
        id=item_id,
        subject=f"order {item_id}",
        body="body",
        extraction={
            "customer_po_text": "PO-9",
            "requested_date_text": "2026-08-01",
            "delivery_address_text": "Botany",
            "buyer_name_text": "Dana",
            "notes": None,
            "line_items": [
                {
                    "product_text": product,
                    "quantity": qty,
                    "unit_text": "each",
                    "unit_price_text": None,
                    "item_notes": None,
                }
            ],
        },
        field_flags=[],
        asks=[],
        violations=[],
        priority=1.0,
        org_id=org_id,
    )


def make_client(items: list[ReviewItem] | None = None) -> TestClient:
    app = create_app(
        Settings(adapter_model="x", vllm_base_url="", vllm_api_key="EMPTY", jwt_secret=SECRET)
    )
    install_stores(app, items if items is not None else [])
    return TestClient(app)


def auth(scopes=REVIEWER, org_id: str = "org-a", sub: str = "rev@a.test") -> dict[str, str]:
    token = issue_token(SECRET, sub, org_id=org_id, scopes=list(scopes))
    return {"Authorization": f"Bearer {token}"}


class FakeSink:
    """An ERP that accepts everything and numbers its receipts."""

    def __init__(self) -> None:
        self.submitted: list = []

    def submit(self, order) -> OrderReceipt:
        self.submitted.append(order)
        return OrderReceipt(
            order_id=f"ORD-TEST-{len(self.submitted)}",
            status="accepted",
            submitted_at="2026-01-01T00:00:00Z",
            total_cents=order.total_cents,
        )


def with_fulfillment(client: TestClient) -> TestClient:
    client.app.state.order_sink = FakeSink()
    client.app.state.notifier = MockNotifier()
    return client


class FakeExtractor:
    """Stands in for the live pipeline; counts how often it was asked."""

    def __init__(self) -> None:
        self.calls = 0

    def _item(self, item_id: str, subject: str, body: str) -> ReviewItem:
        self.calls += 1
        return ReviewItem(
            id=item_id,
            subject=subject,
            body=body,
            extraction=None,
            field_flags=[],
            asks=[],
            violations=[],
            priority=1.0,
        )

    def extract(self, subject: str, body: str, item_id: str) -> ReviewItem:
        return self._item(item_id, subject, body)

    def extract_raw(self, raw: bytes, item_id: str) -> ReviewItem:
        text = raw.decode("utf-8", errors="replace")
        subject = next(
            line.removeprefix("Subject: ")
            for line in text.splitlines()
            if line.startswith("Subject: ")
        )
        return self._item(item_id, subject, text)


class FakeImap:
    """Fake imaplib.IMAP4_SSL serving two unseen order emails and recording
    what it was opened with."""

    seen: list[tuple] = []

    def __init__(self, host, timeout=None):
        FakeImap.seen.append(("host", host))

    def login(self, user, password):
        FakeImap.seen.append(("login", user, password))
        return "OK", []

    def select(self, mailbox):
        return "OK", []

    def search(self, charset, criteria):
        return "OK", [b"1 2"]

    @staticmethod
    def message(num: bytes) -> bytes:
        """A GBK body sent 8-bit: bytes that are not valid UTF-8."""
        n = num.decode()
        head = f"Subject: order {n}\r\nFrom: c@x.com\r\nMessage-ID: <m{n}@x.com>\r\n"
        return (
            head.encode()
            + b"Content-Type: text/plain; charset=gbk\r\nContent-Transfer-Encoding: 8bit\r\n\r\n"
            + f"请发 {n} 箱".encode("gbk")
        )

    def fetch(self, num, parts):
        return "OK", [(b"1 (RFC822 {10}", self.message(num)), b")"]

    def logout(self):
        return "BYE", []

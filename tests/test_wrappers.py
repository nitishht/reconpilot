from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from chaosbank.app import Settings, create_app
from chaosbank.data import TOTAL_ROWS
from reconpilot.clients.base import ApiError
from reconpilot.clients.chaosbank import ChaosBankClient
from reconpilot.clients.razorpay import RazorpayClient
from reconpilot.clients.zoho import ZohoClient


def mock_http(
    handler: Callable[[httpx.Request], httpx.Response], seen: list[httpx.Request]
) -> httpx.Client:
    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return httpx.Client(transport=httpx.MockTransport(wrapped))


def test_razorpay_lists_payments_with_basic_auth() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [{"id": "pay_1"}]})

    http = mock_http(handler, seen)
    http.base_url = "https://api.razorpay.com/v1"
    client = RazorpayClient("rzp_test_x", "s", http=http, sleep=lambda s: None)
    assert [p["id"] for p in client.payments()] == ["pay_1"]
    assert str(seen[0].url).startswith("https://api.razorpay.com/v1/payments")
    assert seen[0].headers["Authorization"].startswith("Basic ")


def test_razorpay_create_order_is_not_retried() -> None:
    seen: list[httpx.Request] = []
    http = mock_http(lambda r: httpx.Response(500), seen)
    http.base_url = "https://api.razorpay.com/v1"
    client = RazorpayClient("rzp_test_x", "s", http=http, sleep=lambda s: None)
    with pytest.raises(ApiError):
        client.create_order(50000, "INV-0001")
    assert len(seen) == 1


def test_zoho_sends_org_id_and_token_header() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "accounts.zoho.in":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(
            200, json={"invoices": [{"invoice_number": "INV-0001"}], "page_context": {}}
        )

    http = mock_http(handler, seen)
    http.base_url = "https://www.zohoapis.in/books/v3"
    client = ZohoClient("cid", "cs", "rt", "60012345", http=http, sleep=lambda s: None)
    assert [i["invoice_number"] for i in client.invoices()] == ["INV-0001"]
    books_call = seen[1]
    assert books_call.url.host == "www.zohoapis.in"
    assert books_call.url.path == "/books/v3/invoices"
    assert books_call.url.params["organization_id"] == "60012345"
    assert books_call.headers["Authorization"] == "Zoho-oauthtoken tok"


def test_chaosbank_client_reads_every_row_with_no_faults() -> None:
    app = create_app(Settings(client_secret="s3cret", admin_key="admin"))
    with TestClient(app) as http:
        client = ChaosBankClient("http://testserver", "chaos-client", "s3cret", http=http)
        rows = list(client.settlements())
    assert len(rows) == TOTAL_ROWS


def test_chaosbank_client_reads_every_payment_with_no_faults() -> None:
    app = create_app(Settings(client_secret="s3cret", admin_key="admin"))
    with TestClient(app) as http:
        client = ChaosBankClient("http://testserver", "chaos-client", "s3cret", http=http)
        rows = list(client.payments())
    assert len({r["id"] for r in rows}) == len(rows) == 508

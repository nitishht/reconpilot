import json
from typing import Any

import httpx
import pytest

from reconpilot.clients.base import ApiError
from reconpilot.clients.zoho import BASE_URL, ZohoClient
from scripts.seed_zoho import (
    DEFAULT_MAX_CALLS,
    BudgetExceeded,
    CallBudget,
    main,
    make_plan,
    upload,
    worst_case_calls,
)

Row = dict[str, Any]


class FakeZoho:
    """Remembers what was created, like a tiny Zoho Books."""

    def __init__(
        self, contacts: list[Row] | None = None, invoices: list[Row] | None = None
    ) -> None:
        self.contact_rows = contacts or []
        self.invoice_rows = invoices or []
        self.calls: list[str] = []
        self.payments: list[Row] = []

    def contacts(self, **filters: Any) -> list[Row]:
        self.calls.append("list_contacts")
        return list(self.contact_rows)

    def invoices(self, **filters: Any) -> list[Row]:
        self.calls.append("list_invoices")
        return list(self.invoice_rows)

    def create_contact(self, body: Row) -> Row:
        self.calls.append("create_contact")
        row = {"contact_id": f"c{len(self.contact_rows)}", "contact_name": body["contact_name"]}
        self.contact_rows.append(row)
        return row

    def create_invoice(self, body: Row) -> Row:
        self.calls.append("create_invoice")
        row = {
            "invoice_id": f"i{len(self.invoice_rows)}",
            "invoice_number": body["invoice_number"],
            "status": "draft",
        }
        self.invoice_rows.append(row)
        return row

    def mark_invoice_sent(self, invoice_id: str) -> None:
        self.calls.append("mark_sent")
        for row in self.invoice_rows:
            if row["invoice_id"] == invoice_id:
                row["status"] = "sent"

    def create_customer_payment(self, body: Row) -> Row:
        self.calls.append("create_payment")
        self.payments.append(body)
        for row in self.invoice_rows:
            if row["invoice_id"] == body["invoices"][0]["invoice_id"]:
                row["status"] = "paid"
        return {"payment_id": f"p{len(self.payments)}"}


def quiet(message: str) -> None:
    pass


def test_plan_has_150_invoices_for_5_customers_within_budget() -> None:
    plan = make_plan()
    assert len(plan.invoices) == 150
    assert len(plan.customers) == 5
    assert worst_case_calls(plan) == 457 <= DEFAULT_MAX_CALLS < 1000


def test_dry_run_sends_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("dry run must not build a client")

    monkeypatch.setattr("scripts.seed_zoho.ZohoClient.from_env", no_network)
    main([])
    assert "Dry run: nothing sent" in capsys.readouterr().out


def test_refuses_a_plan_bigger_than_max_calls() -> None:
    with pytest.raises(SystemExit, match="more calls"):
        main(["--max-calls", "100"])


def test_upload_creates_everything_once() -> None:
    plan = make_plan(limit=3)
    zoho = FakeZoho()
    report = upload(zoho, plan, log=quiet)
    assert report.created["invoices"] == report.created["sent"] == 3
    assert report.created["payments"] == 3
    assert report.created["contacts"] == len(plan.customers)
    payment = zoho.payments[0]
    first = plan.invoices[0]
    assert payment["amount"] == first["total"] / 100  # rupees in Zoho, paise in the seed
    assert payment["reference_number"].startswith("pay_")


def test_second_run_skips_everything() -> None:
    plan = make_plan(limit=3)
    zoho = FakeZoho()
    upload(zoho, plan, log=quiet)
    zoho.calls.clear()
    report = upload(zoho, plan, log=quiet)
    assert zoho.calls == ["list_contacts", "list_invoices"]
    assert report.skipped == {"contacts": len(plan.customers), "invoices": 3}


def test_resumes_an_invoice_left_as_draft() -> None:
    plan = make_plan(limit=1)
    number = plan.invoices[0]["invoice_number"]
    name = plan.customers[0]["name"]
    zoho = FakeZoho(
        contacts=[{"contact_id": "c9", "contact_name": name}],
        invoices=[{"invoice_id": "i9", "invoice_number": number, "status": "draft"}],
    )
    upload(zoho, plan, log=quiet)
    assert zoho.calls == ["list_contacts", "list_invoices", "mark_sent", "create_payment"]


def test_budget_counts_books_calls_only_and_stops() -> None:
    waits: list[float] = []
    budget = CallBudget(max_calls=2, wait=0.7, sleep=waits.append)
    budget(httpx.Request("POST", "https://accounts.zoho.in/oauth/v2/token"))
    budget(httpx.Request("GET", f"{BASE_URL}/invoices"))
    budget(httpx.Request("GET", f"{BASE_URL}/invoices"))
    with pytest.raises(BudgetExceeded):
        budget(httpx.Request("GET", f"{BASE_URL}/invoices"))
    assert budget.used == 2
    assert waits == [0.7, 0.7]


def fake_zoho_http(seen: list[httpx.Request], reply: httpx.Response) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "accounts.zoho.in":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return reply

    return httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(handler))


def test_create_invoice_keeps_our_number() -> None:
    seen: list[httpx.Request] = []
    reply = httpx.Response(201, json={"code": 0, "invoice": {"invoice_id": "9"}})
    client = ZohoClient("cid", "cs", "rt", "600", http=fake_zoho_http(seen, reply))
    assert client.create_invoice({"invoice_number": "INV-000003"}) == {"invoice_id": "9"}
    call = seen[-1]
    assert call.method == "POST"
    assert call.url.path == "/books/v3/invoices"
    assert call.url.params["organization_id"] == "600"
    assert call.url.params["ignore_auto_number_generation"] == "true"
    assert json.loads(call.content) == {"invoice_number": "INV-000003"}


def test_zoho_writes_are_not_retried() -> None:
    seen: list[httpx.Request] = []
    http = fake_zoho_http(seen, httpx.Response(500))
    client = ZohoClient("cid", "cs", "rt", "600", http=http, sleep=lambda s: None)
    with pytest.raises(ApiError):
        client.create_customer_payment({"amount": 1})
    assert sum(1 for r in seen if r.url.host != "accounts.zoho.in") == 1


def test_zoho_error_code_in_body_is_an_error() -> None:
    seen: list[httpx.Request] = []
    reply = httpx.Response(200, json={"code": 1001, "message": "Invoice number exists"})
    client = ZohoClient("cid", "cs", "rt", "600", http=fake_zoho_http(seen, reply))
    with pytest.raises(ApiError, match="code 1001"):
        client.mark_invoice_sent("9")


def test_resumes_an_overdue_invoice() -> None:
    # A sent invoice with a past due date shows as "overdue" in Zoho. It still needs its payment.
    plan = make_plan(limit=1)
    number = plan.invoices[0]["invoice_number"]
    name = plan.customers[0]["name"]
    zoho = FakeZoho(
        contacts=[{"contact_id": "c9", "contact_name": name}],
        invoices=[{"invoice_id": "i9", "invoice_number": number, "status": "overdue"}],
    )
    upload(zoho, plan, log=quiet)
    assert zoho.calls == ["list_contacts", "list_invoices", "create_payment"]


def test_leaves_void_invoices_alone() -> None:
    plan = make_plan(limit=1)
    number = plan.invoices[0]["invoice_number"]
    zoho = FakeZoho(invoices=[{"invoice_id": "i9", "invoice_number": number, "status": "void"}])
    logged: list[str] = []
    report = upload(zoho, plan, log=logged.append)
    assert report.skipped["invoices"] == 1
    assert logged == [f"{number}: skipped, status is void"]

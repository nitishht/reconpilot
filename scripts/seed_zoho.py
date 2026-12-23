"""Upload the 150 Zoho invoices from the seed, with their customers and payments.

Dry run (default): print the plan. No network, no .env.
    python -m scripts.seed_zoho
Upload:
    python -m scripts.seed_zoho --apply --limit 1     try one invoice first
    python -m scripts.seed_zoho --apply

Safe to run again: contacts and invoices that already exist are skipped, and an
invoice that is already "paid" is left alone. Zoho writes are never retried, so if
a call fails the script stops and the next run carries on from there.

Zoho free plan: 1,000 calls a day and about 100 a minute. Every Books call is
counted, the script stops before --max-calls, and it waits between calls.
Needed scopes: ZohoBooks.contacts.ALL, ZohoBooks.invoices.ALL, ZohoBooks.customerpayments.ALL.
"""

import argparse
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx
from dotenv import load_dotenv

from reconpilot.clients.base import TIMEOUT_SECONDS
from reconpilot.clients.zoho import BASE_URL, ZohoClient
from seed.generate import build

Row = dict[str, Any]
ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
DEFAULT_MAX_CALLS = 600  # leaves room for other work today, under the 1,000 a day limit
SECONDS_BETWEEN_CALLS = 1.2  # about 50 calls a minute; 0.7 s hit a Zoho 429
PAYMENT_MODE = "banktransfer"  # Razorpay pays out to the bank
# Zoho statuses of an invoice that is not paid yet. Our seed dates are in the past,
# so a sent invoice soon shows as "overdue", not "sent".
NOT_PAID_YET = {"draft", "sent", "viewed", "overdue", "unpaid"}


class Zoho(Protocol):
    """The parts of ZohoClient this script uses. Tests pass a fake."""

    def contacts(self, **filters: Any) -> Any: ...
    def invoices(self, **filters: Any) -> Any: ...
    def create_contact(self, body: Row) -> Row: ...
    def create_invoice(self, body: Row) -> Row: ...
    def mark_invoice_sent(self, invoice_id: str) -> None: ...
    def create_customer_payment(self, body: Row) -> Row: ...


@dataclass
class Plan:
    customers: list[Row]
    invoices: list[Row]
    payments: dict[str, Row]  # invoice_number -> payment recorded in the books


@dataclass
class Report:
    created: dict[str, int] = field(
        default_factory=lambda: {"contacts": 0, "invoices": 0, "sent": 0, "payments": 0}
    )
    skipped: dict[str, int] = field(default_factory=lambda: {"contacts": 0, "invoices": 0})


class BudgetExceeded(Exception):
    pass


class CallBudget:
    """Counts every Zoho Books call, and waits a little before each one."""

    def __init__(
        self, max_calls: int, wait: float, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self.max_calls = max_calls
        self.wait = wait
        self.sleep = sleep
        self.used = 0

    def __call__(self, request: httpx.Request) -> None:
        if request.url.host != httpx.URL(BASE_URL).host:
            return  # token refresh calls go to accounts.zoho.in and are not Books calls
        if self.used >= self.max_calls:
            raise BudgetExceeded(f"stopped at {self.used} calls (--max-calls)")
        self.used += 1
        self.sleep(self.wait)


def make_plan(limit: int | None = None) -> Plan:
    data = build()
    invoices = [i for i in data.invoices if i["books"] == "zoho"][:limit]
    used = {i["customer_id"] for i in invoices}
    customers = [c for c in data.customers if c["id"] in used]
    payments = {p["invoice_number"]: p for p in data.book_payments if p["books"] == "zoho"}
    return Plan(customers, invoices, payments)


def worst_case_calls(plan: Plan) -> int:
    """List contacts and invoices (one page each per 200), then up to 3 calls per invoice."""
    list_pages = 2 * (1 + len(plan.invoices) // 200)
    return list_pages + len(plan.customers) + 3 * len(plan.invoices)


def rupees(paise: int) -> float:
    return round(paise / 100, 2)


def contact_body(customer: Row) -> Row:
    name = customer["name"]
    return {"contact_name": name, "company_name": name, "contact_type": "customer"}


def invoice_body(invoice: Row, customer_id: str) -> Row:
    return {
        "customer_id": customer_id,
        "invoice_number": invoice["invoice_number"],
        "reference_number": invoice["invoice_number"],  # same as the Razorpay receipt
        "date": invoice["date"],
        "due_date": invoice["date"],
        "notes": invoice["notes"],
        "line_items": [
            {"name": item["name"], "rate": rupees(item["rate"]), "quantity": item["quantity"]}
            for item in invoice["line_items"]
        ],
    }


def payment_body(payment: Row, customer_id: str, invoice_id: str) -> Row:
    amount = rupees(payment["amount"])
    return {
        "customer_id": customer_id,
        "payment_mode": PAYMENT_MODE,
        "amount": amount,
        "date": payment["date"],
        "reference_number": payment["reference_number"],  # the Razorpay payment id
        "invoices": [{"invoice_id": invoice_id, "amount_applied": amount}],
    }


def upload(zoho: Zoho, plan: Plan, log: Callable[[str], None] = print) -> Report:
    report = Report()

    # 1. Customers, matched by name.
    contact_ids = {c["contact_name"]: c["contact_id"] for c in zoho.contacts()}
    customer_ids: dict[str, str] = {}  # our customer id -> Zoho contact id
    for customer in plan.customers:
        if customer["name"] in contact_ids:
            report.skipped["contacts"] += 1
        else:
            contact = zoho.create_contact(contact_body(customer))
            contact_ids[customer["name"]] = contact["contact_id"]
            report.created["contacts"] += 1
        customer_ids[customer["id"]] = contact_ids[customer["name"]]

    # 2. Invoices, matched by invoice number. One list call instead of one per invoice.
    existing = {i["invoice_number"]: i for i in zoho.invoices()}
    for invoice in plan.invoices:
        number = invoice["invoice_number"]
        customer_id = customer_ids[invoice["customer_id"]]
        found = existing.get(number)
        if found and found["status"] not in NOT_PAID_YET:
            report.skipped["invoices"] += 1  # paid, part paid or void: leave it alone
            if found["status"] != "paid":
                log(f"{number}: skipped, status is {found['status']}")
            continue
        if found:
            invoice_id, status = found["invoice_id"], found["status"]
        else:
            created = zoho.create_invoice(invoice_body(invoice, customer_id))
            invoice_id, status = created["invoice_id"], "draft"
            report.created["invoices"] += 1
        if status == "draft":
            zoho.mark_invoice_sent(invoice_id)
            report.created["sent"] += 1
        payment = plan.payments[number]
        zoho.create_customer_payment(payment_body(payment, customer_id, invoice_id))
        report.created["payments"] += 1
        log(f"{number}: done")
    return report


def print_plan(plan: Plan, max_calls: int) -> None:
    total = sum(i["total"] for i in plan.invoices)
    print(f"Customers: {len(plan.customers)}")
    print(f"Invoices:  {len(plan.invoices)}  (total {rupees(total):,.2f} INR)")
    print(f"Payments:  {len(plan.invoices)}")
    print(f"Calls:     at most {worst_case_calls(plan)} (limit {max_calls})")
    first = plan.invoices[0]
    print(f"First invoice: {first['invoice_number']} on {first['date']}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="really upload to Zoho")
    parser.add_argument("--limit", type=int, help="only the first N invoices")
    parser.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS)
    args = parser.parse_args(argv)

    plan = make_plan(args.limit)
    print_plan(plan, args.max_calls)
    if worst_case_calls(plan) > args.max_calls:
        raise SystemExit("Plan needs more calls than --max-calls. Use --limit.")
    if not args.apply:
        print("Dry run: nothing sent. Add --apply to upload.")
        return

    load_dotenv(ENV_PATH)
    budget = CallBudget(args.max_calls, SECONDS_BETWEEN_CALLS)
    http = httpx.Client(
        base_url=BASE_URL, timeout=TIMEOUT_SECONDS, event_hooks={"request": [budget]}
    )
    zoho = ZohoClient.from_env(http=http)
    try:
        report = upload(zoho, plan)
    finally:
        print(f"Zoho Books calls used: {budget.used}")
    print(f"Created: {report.created}")
    print(f"Skipped: {report.skipped}")


if __name__ == "__main__":
    main()

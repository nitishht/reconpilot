"""What the pages say about each flagged payment. Every amount and status is read from the records.

The browser gets finished text, so it never does sums and never guesses a status.
"""

from datetime import date
from functools import cache
from typing import Any

from reconpilot.agent.data import load, read_seed
from reconpilot.matching import FEE_PERCENT
from reconpilot.money import rupees

Row = dict[str, Any]

# In the order the pages show them.
NAMES = {
    "missing_settlement": "Missing settlement",
    "duplicate_payment": "Duplicate payment",
    "refund_not_in_books": "Refund not in books",
    "amount_mismatch": "Amount mismatch",
    "fee_mismatch": "Fee mismatch",
    "paid_no_invoice": "Paid, no invoice",
}
# What the big amount means.
SAY = {
    "missing_settlement": "never reached the bank",
    "duplicate_payment": "paid a second time",
    "refund_not_in_books": "refunded, but not in the books",
    "amount_mismatch": "short on the invoice",
    "fee_mismatch": "more than the bank should have taken",
    "paid_no_invoice": "paid, with no invoice behind it",
}
NONE = "None found"
WORDS = ["None", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"]


def in_words(count: int) -> str:
    return WORDS[count] if count < len(WORDS) else str(count)


def short_date(iso: str) -> str:
    """2026-11-05 -> 5 Nov"""
    day = date.fromisoformat(iso)
    return f"{day.day} {day:%b}"


def describe(m: Row) -> Row:
    """One flagged payment: its header, and one row each for the books, the payment and the bank."""
    data, kind, number = load(), m["mismatch_type"], m["invoice_number"]
    payment = next(p for p in data.payments if p["id"] == m["payment_id"])
    invoice = next((i for i in data.invoices if i["invoice_number"] == number), None)
    settlement = next((s for s in data.settlements if s["payment_id"] == payment["id"]), None)
    all_paid = [p["amount"] for p in data.payments if p["receipt"] == number]
    entries = [b["amount"] for b in read_seed("book_payments") if b["invoice_number"] == number]
    book_refunds = [r["amount"] for r in data.book_refunds if r["invoice_number"] == number]

    paid, billed = rupees(payment["amount"]), rupees(invoice["total"]) if invoice else NONE
    agreed_fee = rupees(payment["amount"] * FEE_PERCENT // 100)
    fee = rupees(settlement["fee"]) if settlement else NONE
    refunded = rupees(payment["amount_refunded"])
    recorded = "Recorded" if invoice else NONE
    settled = "Settled" if settlement else NONE

    # One line of figures, then what to show for the books, the payment and the bank.
    # True marks the values that disagree.
    line, books, paid_row, bank = {
        "missing_settlement": (
            f"Captured {paid}, reached the bank {rupees(settlement['amount'] if settlement else 0)}",
            ("Invoice", recorded, False),
            ("Captured", paid, True),
            ("Settlement", settled, True),
        ),
        "duplicate_payment": (
            f"Paid in total {rupees(sum(all_paid))}, invoice {billed}",
            ("Entries", in_words(len(entries)), True),
            ("Payments", in_words(len(all_paid)), True),
            ("Status", settled, False),
        ),
        "refund_not_in_books": (
            f"Refunded {refunded}, in the books {rupees(sum(book_refunds))}",
            ("Refund entry", in_words(len(book_refunds)) if book_refunds else NONE, True),
            ("Refunded", refunded, True),
            ("Status", settled, False),
        ),
        "amount_mismatch": (
            f"Invoice {billed}, paid {paid}",
            ("Invoice total", billed, True),
            ("Paid", paid, True),
            ("Status", settled, False),
        ),
        "fee_mismatch": (
            f"Bank took {fee}, agreed fee {agreed_fee}",
            ("Invoice", recorded, False),
            ("Agreed fee", agreed_fee, True),
            ("Fee taken", fee, True),
        ),
        "paid_no_invoice": (
            f"Captured {paid}, in the books {rupees(sum(entries))}",
            ("Invoice", recorded, True),
            ("Captured", paid, True),
            ("Status", settled, False),
        ),
    }[kind]
    ids = [number, payment["id"], settlement["id"] if settlement else ""]
    return {
        "kind": kind,
        "name": NAMES[kind],
        "invoice": number,
        "payment_id": payment["id"],
        "settlement_id": ids[2],
        # With no invoice in the books, the agent has to start from the payment.
        "ask_id": payment["id"] if kind == "paid_no_invoice" else number,
        "date": short_date(m["date"]),
        "value_paise": m["value_paise"],
        "amount": rupees(m["value_paise"]),
        "say": SAY[kind],
        "line": line,
        "evidence": [
            {"who": who, "label": label, "id": id, "value": value, "differs": differs}
            for who, id, (label, value, differs) in zip(
                ("Books", "Payment", "Bank"), ids, (books, paid_row, bank), strict=True
            )
        ],
    }


@cache  # the records never change while the app runs
def flagged_payments() -> list[Row]:
    """All of them, by reason, highest value first."""
    order = list(NAMES)
    rows = [describe(m) for m in load().mismatches]
    return sorted(rows, key=lambda r: (order.index(r["kind"]), -r["value_paise"]))

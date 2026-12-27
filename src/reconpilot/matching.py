"""The matching rules: the same ones as Databricks/03_gold.ipynb, in plain Python.

Used by scripts/measure_findings.py and by the agent, so both always agree.
Money is in paise.
"""

from collections import defaultdict
from typing import Any

Row = dict[str, Any]

FEE_PERCENT = 2  # the agreed fee, rounded down

VALUE_RULES = {
    "amount_mismatch": "difference between the invoice and the payment",
    "duplicate_payment": "the repeated payment",
    "fee_mismatch": "extra fee above the agreed rate, before tax",
    "missing_settlement": "the full payment",
    "paid_no_invoice": "the payment amount",
    "refund_not_in_books": "the refund amount",
}
# How we say each type to a person.
TYPE_NAMES = {
    "amount_mismatch": "amount mismatch",
    "duplicate_payment": "duplicate payment",
    "fee_mismatch": "fee mismatch",
    "missing_settlement": "missing settlement",
    "paid_no_invoice": "paid, no invoice",
    "refund_not_in_books": "refund not in books",
}
# money: someone still has to pay or be repaid.
# records: the money moved correctly, but the books are missing an entry.
GAPS = {
    "amount_mismatch": "money",
    "duplicate_payment": "money",
    "fee_mismatch": "money",
    "missing_settlement": "money",
    "paid_no_invoice": "records",
    "refund_not_in_books": "records",
}


def find_mismatches(
    invoices: list[Row], payments: list[Row], settlements: list[Row], book_refunds: list[Row]
) -> list[Row]:
    billed = {i["invoice_number"]: int(i["total"]) for i in invoices}
    fees = {s["payment_id"]: int(s["fee"]) for s in settlements}
    in_books = {(r["invoice_number"], int(r["amount_paise"])) for r in book_refunds}
    found: list[Row] = []
    copies_seen: dict[tuple[str, int], int] = defaultdict(int)

    captured = [p for p in payments if p["status"] == "captured"]
    for p in sorted(captured, key=lambda p: (int(p["created_at"]), p["id"])):
        number, paid, refunded = p["receipt"], int(p["amount"]), int(p["amount_refunded"])
        copies_seen[number, paid] += 1
        is_repeat = copies_seen[number, paid] > 1

        problems: dict[str, int] = {}  # type -> value in paise
        if number not in billed:
            problems["paid_no_invoice"] = paid
        elif not is_repeat and paid != billed[number]:
            problems["amount_mismatch"] = abs(billed[number] - paid)
        if is_repeat:
            problems["duplicate_payment"] = paid
        if p["id"] not in fees:
            problems["missing_settlement"] = paid
        elif fees[p["id"]] != paid * FEE_PERCENT // 100:
            problems["fee_mismatch"] = abs(fees[p["id"]] - paid * FEE_PERCENT // 100)
        if refunded > 0 and (number, refunded) not in in_books:
            problems["refund_not_in_books"] = refunded

        for kind, value in problems.items():
            found.append(
                {
                    "type": kind,
                    "invoice_number": number,
                    "payment_id": p["id"],
                    "value_paise": value,
                }
            )
    return found

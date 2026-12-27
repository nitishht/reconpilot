"""The records the agent can look at. Loaded once from the synthetic seed files."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from reconpilot.matching import FEE_PERCENT, find_mismatches
from reconpilot.money import rupees

Row = dict[str, Any]
SEED_DIR = Path(__file__).resolve().parents[3] / "seed" / "data"


@dataclass
class Records:
    invoices: list[Row]
    payments: list[Row]
    settlements: list[Row]
    book_refunds: list[Row]
    mismatches: list[Row]


def read_seed(name: str) -> list[Row]:
    return json.loads((SEED_DIR / f"{name}.json").read_text(encoding="utf-8"))


def explain(kind: str, payment: Row, invoice: Row | None, settlement: Row | None) -> str:
    """Say what differs. Code does the sums here, so the model never has to."""
    paid = payment["amount"]
    if kind == "amount_mismatch" and invoice:
        total = invoice["total"]
        gap = rupees(abs(total - paid))
        return f"invoice total is {rupees(total)}, payment is {rupees(paid)}, difference {gap}"
    if kind == "fee_mismatch" and settlement:
        agreed = paid * FEE_PERCENT // 100
        fee = settlement["fee"]
        gap = rupees(abs(fee - agreed))
        return f"bank took a fee of {rupees(fee)}, agreed fee is {rupees(agreed)}, difference {gap}"
    return {
        "duplicate_payment": "same invoice and amount as an earlier payment",
        "missing_settlement": "payment was captured but has no bank settlement",
        "paid_no_invoice": "payment points to an invoice that is not in the books",
        "refund_not_in_books": "refund has no matching entry in the books",
    }[kind]


@cache  # the files are read on the first call only
def load() -> Records:
    invoices = read_seed("invoices")
    payments = read_seed("payments")
    settlements = read_seed("settlements")
    # The rules call this column amount_paise, as in the Databricks export.
    book_refunds = [{**r, "amount_paise": r["amount"]} for r in read_seed("book_refunds")]

    invoice_by_number = {i["invoice_number"]: i for i in invoices}
    payment_by_id = {p["id"]: p for p in payments}
    settlement_by_payment = {s["payment_id"]: s for s in settlements}

    mismatches = []
    for found in find_mismatches(invoices, payments, settlements, book_refunds):
        kind, payment = found["type"], payment_by_id[found["payment_id"]]
        invoice = invoice_by_number.get(found["invoice_number"])
        settlement = settlement_by_payment.get(payment["id"])
        mismatches.append(
            {
                "mismatch_id": f"{kind}:{payment['id']}",
                "mismatch_type": kind,
                "date": datetime.fromtimestamp(payment["created_at"], UTC).date().isoformat(),
                "invoice_number": found["invoice_number"],
                "payment_id": payment["id"],
                "settlement_id": settlement["id"] if settlement else None,
                "detail": explain(kind, payment, invoice, settlement),
                "value_paise": found["value_paise"],
            }
        )
    return Records(invoices, payments, settlements, book_refunds, mismatches)

from typing import Any

from reconpilot.matching import GAPS, VALUE_RULES, find_mismatches
from scripts.measure_findings import summarise

Row = dict[str, Any]


def payment(pid: str, receipt: str, amount: int, at: int = 0, refunded: int = 0) -> Row:
    return {
        "id": pid,
        "receipt": receipt,
        "amount": str(amount),
        "amount_refunded": str(refunded),
        "status": "captured",
        "created_at": str(at),
    }


def test_each_type_is_found_with_its_value() -> None:
    numbers = ["ok", "short", "twice", "fee", "unsettled", "refund", "refund_ok"]
    invoices = [{"invoice_number": n, "total": "10000"} for n in numbers]
    payments = [
        payment("p_ok", "ok", 10000),
        payment("p_short", "short", 9000),
        payment("p_twice2", "twice", 10000, at=60),  # listed first, but paid later
        payment("p_twice1", "twice", 10000, at=1),
        payment("p_fee", "fee", 10000),
        payment("p_unsettled", "unsettled", 10000),
        payment("p_refund", "refund", 10000, refunded=5000),
        payment("p_refund_ok", "refund_ok", 10000, refunded=5000),
        payment("p_orphan", "no_invoice", 7000),
    ]
    settlements = [
        {"payment_id": p["id"], "fee": str(int(p["amount"]) * 2 // 100)}
        for p in payments
        if p["id"] != "p_unsettled"
    ]
    next(s for s in settlements if s["payment_id"] == "p_fee")["fee"] = "300"
    refunds = [{"invoice_number": "refund_ok", "amount_paise": "5000"}]

    found = find_mismatches(invoices, payments, settlements, refunds)
    assert {(r["type"], r["payment_id"], r["value_paise"]) for r in found} == {
        ("amount_mismatch", "p_short", 1000),
        ("duplicate_payment", "p_twice2", 10000),
        ("fee_mismatch", "p_fee", 100),
        ("missing_settlement", "p_unsettled", 10000),
        ("paid_no_invoice", "p_orphan", 7000),
        ("refund_not_in_books", "p_refund", 5000),
    }
    assert len(found) == len(VALUE_RULES)
    assert summarise(found)["fee_mismatch"]["value_paise"] == 100


def test_a_type_with_no_rows_is_zero() -> None:
    assert summarise([])["fee_mismatch"] == {
        "gap": "money",
        "count": 0,
        "value_paise": 0,
        "example": None,
    }


def test_every_type_has_a_gap() -> None:
    assert GAPS.keys() == VALUE_RULES.keys()
    assert set(GAPS.values()) == {"money", "records"}

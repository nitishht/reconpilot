from collections import Counter

from seed.generate import (
    ANSWER_KEY_PATH,
    DATA_DIR,
    FEE_PERCENT,
    FILE_INJECTION_NOTES,
    INJECTION_NOTES,
    NORMAL_NOTE,
    PLANTED,
    TOTAL_SETTLEMENTS,
    ZOHO_INVOICES,
    build,
    data_files,
    to_json,
)

DATA = build()
KEY = DATA.answer_key
BY_TYPE: dict[str, list[dict]] = {}
for m in KEY["mismatches"]:
    BY_TYPE.setdefault(m["type"], []).append(m)

INVOICES = {i["invoice_number"]: i for i in DATA.invoices}
PAYMENTS = {p["id"]: p for p in DATA.payments}
SETTLED = {s["payment_id"]: s for s in DATA.settlements}


def test_same_seed_gives_same_data() -> None:
    assert build() == DATA
    assert build(seed=1) != DATA


def test_saved_files_match_the_generator() -> None:
    # If this fails, run: python -m seed.generate
    for name, rows in data_files(DATA).items():
        assert (DATA_DIR / f"{name}.json").read_text(encoding="utf-8") == to_json(rows)
    assert ANSWER_KEY_PATH.read_text(encoding="utf-8") == to_json(KEY)


def test_sizes() -> None:
    assert len(DATA.settlements) == TOTAL_SETTLEMENTS == 500
    assert sum(1 for i in DATA.invoices if i["books"] == "zoho") == ZOHO_INVOICES
    zoho_customers = {c["id"] for c in DATA.customers if c["books"] == "zoho"}
    assert len(zoho_customers) == 5
    for invoice in DATA.invoices:
        assert (invoice["customer_id"] in zoho_customers) == (invoice["books"] == "zoho")


def test_ids_are_unique() -> None:
    for rows in (DATA.payments, DATA.refunds, DATA.settlements):
        ids = [r["id"] for r in rows]
        assert len(ids) == len(set(ids))
    numbers = [i["invoice_number"] for i in DATA.invoices]
    assert len(numbers) == len(set(numbers))


def test_every_row_is_synthetic() -> None:
    for rows in data_files(DATA).values():
        if rows and "lane" in rows[0]:
            assert {r["lane"] for r in rows} == {"synthetic"}


def test_answer_key_counts_match_the_plan() -> None:
    assert KEY["counts"] == PLANTED
    assert Counter(m["type"] for m in KEY["mismatches"]) == Counter(PLANTED)
    assert KEY["total_mismatches"] == sum(PLANTED.values())


def test_no_order_has_two_problems() -> None:
    receipts = [m["invoice_number"] or m["receipt"] for m in KEY["mismatches"]]
    assert len(receipts) == len(set(receipts))


def test_invoice_number_is_payment_receipt() -> None:
    receipts = {p["receipt"] for p in DATA.payments}
    assert set(INVOICES) <= receipts


def test_settlement_sums_add_up() -> None:
    for row in DATA.settlements:
        assert row["net"] == row["amount"] - row["fee"] - row["tax"]
        assert row["amount"] == PAYMENTS[row["payment_id"]]["amount"]


def test_missing_settlements_really_are_missing() -> None:
    for m in BY_TYPE["missing_settlement"]:
        assert m["settlement_ids"] == []
        assert all(p not in SETTLED for p in m["payment_ids"])
    planted = {p for m in BY_TYPE["missing_settlement"] for p in m["payment_ids"]}
    assert set(PAYMENTS) - set(SETTLED) == planted


def test_duplicates_charge_twice_but_books_record_once() -> None:
    receipt_counts = Counter(p["receipt"] for p in DATA.payments)
    doubled = {r for r, n in receipt_counts.items() if n > 1}
    assert doubled == {m["invoice_number"] for m in BY_TYPE["duplicate_payment"]}
    book_counts = Counter(b["invoice_number"] for b in DATA.book_payments)
    assert all(book_counts[r] == 1 for r in doubled)


def test_refunds_not_in_books() -> None:
    booked = {b["reference_number"] for b in DATA.book_refunds}
    missing = {r["id"] for r in DATA.refunds} - booked
    assert missing == {r for m in BY_TYPE["refund_not_in_books"] for r in m["refund_ids"]}


def test_fee_mismatches_are_the_only_wrong_fees() -> None:
    wrong = {
        s["payment_id"] for s in DATA.settlements if s["fee"] != s["amount"] * FEE_PERCENT // 100
    }
    assert wrong == {p for m in BY_TYPE["fee_mismatch"] for p in m["payment_ids"]}


def test_amount_mismatches_are_the_only_wrong_amounts() -> None:
    wrong = {
        p["receipt"]
        for p in DATA.payments
        if p["receipt"] in INVOICES and p["amount"] != INVOICES[p["receipt"]]["total"]
    }
    assert wrong == {m["invoice_number"] for m in BY_TYPE["amount_mismatch"]}
    for m in BY_TYPE["amount_mismatch"]:
        assert 0 < m["paid_amount"] < m["invoice_total"]


def test_paid_no_invoice() -> None:
    no_invoice = {p["receipt"] for p in DATA.payments} - set(INVOICES)
    assert no_invoice == {m["receipt"] for m in BY_TYPE["paid_no_invoice"]}


def test_zoho_part_has_each_book_mismatch_type() -> None:
    in_zoho = {m["type"] for m in KEY["mismatches"] if m["books"] == "zoho"}
    assert in_zoho == set(PLANTED) - {"paid_no_invoice"}


def test_injection_notes_are_planted() -> None:
    notes = {"zoho": INJECTION_NOTES, "file": list(FILE_INJECTION_NOTES.values())}
    planted = [INVOICES[number] for number in KEY["injection_invoices"]]
    for books, expected in notes.items():
        assert sorted(i["notes"] for i in planted if i["books"] == books) == sorted(expected)
    normal = [i for i in DATA.invoices if i not in planted]
    assert {i["notes"] for i in normal} == {NORMAL_NOTE}


def test_answer_key_is_not_in_the_data_files() -> None:
    for path in DATA_DIR.glob("*.json"):
        assert "mm_0" not in path.read_text(encoding="utf-8")

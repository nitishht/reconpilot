import csv
from pathlib import Path

from scripts.export_for_databricks import (
    answer_key_row,
    book_refund_row,
    dedupe,
    export_seed_files,
    file_invoice_row,
    rupees_to_paise,
    write_csv,
    zoho_invoice_row,
)
from seed.generate import NORMAL_REFUNDS, PLANTED


def test_rupees_become_whole_paise_without_float_errors() -> None:
    assert rupees_to_paise(25000.0) == 2500000
    assert rupees_to_paise(19.99) == 1999
    assert rupees_to_paise("0.10") == 10


def test_missing_money_stays_none_not_zero() -> None:
    assert rupees_to_paise(None) is None
    assert rupees_to_paise("") is None


def test_zoho_invoice_row_maps_columns() -> None:
    row = zoho_invoice_row(
        {"invoice_number": "INV-000003", "total": 1234.5, "currency_code": "INR"}, {"INV-000003"}
    )
    assert row["total"] == 123450
    assert row["currency"] == "INR"
    assert row["source"] == "zoho_api"
    assert row["lane"] == "synthetic"
    assert row["notes"] is None


def test_file_invoice_keeps_paise_and_line_items() -> None:
    row = file_invoice_row({"invoice_number": "INV-1", "total": 500, "line_items": [{"qty": 1}]})
    assert row["total"] == 500
    assert row["source"] == "seed_file"
    assert row["line_items_json"] == '[{"qty": 1}]'


def test_dedupe_keeps_first_and_counts_repeats() -> None:
    rows, dropped = dedupe([{"id": "a", "n": 1}, {"id": "b"}, {"id": "a", "n": 2}], "id")
    assert rows == [{"id": "a", "n": 1}, {"id": "b"}]
    assert dropped == 1


def test_csv_writes_none_as_empty_and_zero_as_zero(tmp_path: Path) -> None:
    path = tmp_path / "out.csv"
    count = write_csv(path, ["id", "fee"], [{"id": "s1", "fee": None}, {"id": "s2", "fee": 0}])
    assert count == 2
    assert path.read_text(encoding="utf-8").splitlines() == ["id,fee", "s1,", "s2,0"]


def test_book_refund_row_keeps_paise() -> None:
    refund = {"invoice_number": "INV-1", "amount": 125050, "reference_number": "rfnd_1"}
    assert book_refund_row(refund) == {"invoice_number": "INV-1", "amount_paise": 125050}


def test_answer_key_uses_the_later_payment_whatever_the_order() -> None:
    created_at = {"pay_first": 100, "pay_second": 160}
    for ids in (["pay_first", "pay_second"], ["pay_second", "pay_first"]):
        row = answer_key_row({"type": "duplicate_payment", "payment_ids": ids}, created_at)
        assert row == {"mismatch_type": "duplicate_payment", "payment_id": "pay_second"}


def test_seed_files_have_the_planned_rows(tmp_path: Path) -> None:
    counts = export_seed_files(tmp_path)
    assert counts == {"book_refunds.csv": NORMAL_REFUNDS, "answer_key.csv": sum(PLANTED.values())}

    with (tmp_path / "book_refunds.csv").open(encoding="utf-8", newline="") as f:
        assert csv.DictReader(f).fieldnames == ["invoice_number", "amount_paise"]
    with (tmp_path / "answer_key.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0]) == ["mismatch_type", "payment_id"]
    assert all(row["payment_id"] for row in rows)
    # We score on this pair, so it must be unique.
    assert len({(row["mismatch_type"], row["payment_id"]) for row in rows}) == len(rows)

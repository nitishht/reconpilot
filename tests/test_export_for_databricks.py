from pathlib import Path

from scripts.export_for_databricks import (
    dedupe,
    file_invoice_row,
    rupees_to_paise,
    write_csv,
    zoho_invoice_row,
)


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

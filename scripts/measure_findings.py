"""Rupee value of every mismatch, for the results page.

Applies the same rules as Databricks/03_gold.ipynb to the CSVs in data/export.
It never reads the answer key. It stops if its counts differ from the Databricks
score, so the two results files always agree. Money is in paise.

Run:  python -m scripts.measure_findings
"""

import csv
import json
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

Row = dict[str, Any]
ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = ROOT / "data" / "export"
RESULTS_DIR = ROOT / "results"
SCORE_FILE = RESULTS_DIR / "recon_score_2026-12-26.json"
FEE_PERCENT = 2  # the agreed fee, rounded down

VALUE_RULES = {
    "amount_mismatch": "difference between the invoice and the payment",
    "duplicate_payment": "the repeated payment",
    "fee_mismatch": "extra fee above the agreed rate, before tax",
    "missing_settlement": "the full payment",
    "paid_no_invoice": "the payment amount",
    "refund_not_in_books": "the refund amount",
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


def read_csv(name: str) -> list[Row]:
    with (EXPORT_DIR / f"{name}.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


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


def summarise(found: list[Row]) -> dict[str, Row]:
    """Count, total value and one example (the earliest) for each type."""
    by_type: dict[str, Row] = {}
    for kind in VALUE_RULES:
        rows = [r for r in found if r["type"] == kind]
        example = {k: v for k, v in rows[0].items() if k != "type"} if rows else None
        by_type[kind] = {
            "gap": GAPS[kind],
            "count": len(rows),
            "value_paise": sum(r["value_paise"] for r in rows),
            "example": example,
        }
    return by_type


def gap_total(by_type: dict[str, Row], gap: str) -> int:
    return sum(r["value_paise"] for r in by_type.values() if r["gap"] == gap)


def main() -> None:
    names = ["invoices", "payments", "settlements", "book_refunds"]
    tables = {name: read_csv(name) for name in names}
    found = find_mismatches(**tables)
    by_type = summarise(found)

    score = json.loads(SCORE_FILE.read_text(encoding="utf-8"))["by_type"]
    for kind, row in by_type.items():
        flagged = score[kind]["tp"] + score[kind]["fp"]
        if row["count"] != flagged:
            raise SystemExit(f"{kind}: {row['count']} here, {flagged} in Databricks. Not saved.")

    report = {
        "what": "Rupee value of the mismatches found, by type",
        "date": date.today().isoformat(),
        "source": "scripts/measure_findings.py: the gold rules, run locally on data/export",
        "lane": "synthetic",
        "rows_checked": {name: len(rows) for name, rows in tables.items()},
        "payments_flagged": len({r["payment_id"] for r in found}),
        "value_rules": VALUE_RULES,
        "by_type": by_type,
        "total": {
            "count": sum(r["count"] for r in by_type.values()),
            "value_paise": sum(r["value_paise"] for r in by_type.values()),
            "money_gap_paise": gap_total(by_type, "money"),
            "records_gap_paise": gap_total(by_type, "records"),
        },
    }
    path = RESULTS_DIR / f"recon_findings_{report['date']}.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {path.name}: {report['total']}")


if __name__ == "__main__":
    main()

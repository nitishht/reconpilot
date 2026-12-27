"""Rupee value of every mismatch, for the results page.

Applies the rules in reconpilot/matching.py to the CSVs in data/export.
It never reads the answer key. It stops if its counts differ from the Databricks
score, so the two results files always agree. Money is in paise.

Run:  python -m scripts.measure_findings
"""

import csv
import json
from datetime import date
from pathlib import Path
from typing import Any

from reconpilot.matching import GAPS, VALUE_RULES, find_mismatches

Row = dict[str, Any]
ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = ROOT / "data" / "export"
RESULTS_DIR = ROOT / "results"
SCORE_FILE = RESULTS_DIR / "recon_score_2026-12-26.json"


def read_csv(name: str) -> list[Row]:
    with (EXPORT_DIR / f"{name}.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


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

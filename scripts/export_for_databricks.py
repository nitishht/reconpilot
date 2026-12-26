"""Export invoices, payments and settlements to CSV files for Databricks.

- invoices:    Zoho Books (the 150 "zoho" invoices) plus the seed's "file" invoices,
               the ones the shop keeps outside Zoho. The column `source` says which.
- payments:    ChaosBank GET /payments, faults ON.
- settlements: ChaosBank GET /settlements, faults ON.
- book_refunds: refunds recorded in the books. From the seed: we don't upload refunds to Zoho.
- answer_key:  the planted mismatches, for scoring only. The agent must never read it.

ChaosBank runs locally with throwaway secrets, like measure_survival.py.
Money stays in paise as integers. Missing values stay empty, never 0.
ChaosBank repeats rows on purpose, so rows are deduped by id here.

Run:  python -m scripts.export_for_databricks
      python -m scripts.export_for_databricks --seed-only   (last two files, no API calls)
"""

import argparse
import csv
import json
import secrets
from collections.abc import Iterable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

from chaosbank.app import Settings
from reconpilot.clients.base import TIMEOUT_SECONDS
from reconpilot.clients.chaosbank import ChaosBankClient
from reconpilot.clients.zoho import ZohoClient
from scripts.measure_survival import CLIENT_ID, FAULTS, start_chaosbank

Row = dict[str, Any]
ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "export"
SEED_INVOICES = ROOT / "seed" / "data" / "invoices.json"
SEED_PAYMENTS = ROOT / "seed" / "data" / "payments.json"
SEED_BOOK_REFUNDS = ROOT / "seed" / "data" / "book_refunds.json"
ANSWER_KEY = ROOT / "seed" / "answer_key.json"

INVOICE_COLUMNS = [
    "invoice_number", "date", "customer_id", "total", "currency", "notes",
    "books", "lane", "source", "line_items_json",
]  # fmt: skip
PAYMENT_COLUMNS = [
    "id", "order_id", "receipt", "amount", "amount_refunded", "currency",
    "status", "method", "email", "created_at", "lane",
]  # fmt: skip
SETTLEMENT_COLUMNS = [
    "id", "payment_id", "amount", "fee", "tax", "net", "currency", "settled_on", "utr", "lane",
]  # fmt: skip
BOOK_REFUND_COLUMNS = ["invoice_number", "amount_paise"]
ANSWER_KEY_COLUMNS = ["mismatch_type", "payment_id"]


def rupees_to_paise(value: Any) -> int | None:
    """Zoho gives rupees as a decimal number. Decimal avoids float rounding errors."""
    if value is None or value == "":
        return None
    return int(Decimal(str(value)) * 100)


def zoho_invoice_row(invoice: Row, seed_numbers: set[str]) -> Row:
    """Zoho's list reply in our column names. Zoho's own customer id is kept."""
    number = invoice.get("invoice_number")
    return {
        "invoice_number": number,
        "date": invoice.get("date"),
        "customer_id": invoice.get("customer_id"),
        "total": rupees_to_paise(invoice.get("total")),
        "currency": invoice.get("currency_code"),
        "notes": invoice.get("notes"),  # the list reply may leave this out: stays empty
        "books": "zoho",
        "lane": "synthetic" if number in seed_numbers else None,
        "source": "zoho_api",
        "line_items_json": None,
    }


def file_invoice_row(invoice: Row) -> Row:
    return {
        **{k: invoice.get(k) for k in INVOICE_COLUMNS},
        "source": "seed_file",
        "line_items_json": json.dumps(invoice.get("line_items")),
    }


def book_refund_row(refund: Row) -> Row:
    return {"invoice_number": refund["invoice_number"], "amount_paise": refund["amount"]}


def answer_key_row(mismatch: Row, created_at: dict[str, int]) -> Row:
    """One payment per mismatch. For a duplicate, the later payment is the mistake."""
    latest = max(mismatch["payment_ids"], key=lambda payment_id: created_at[payment_id])
    return {"mismatch_type": mismatch["type"], "payment_id": latest}


def dedupe(rows: Iterable[Row], key: str) -> tuple[list[Row], int]:
    """Keep the first row for each key. Return the rows and how many repeats were dropped."""
    seen: set[Any] = set()
    kept: list[Row] = []
    dropped = 0
    for row in rows:
        if row[key] in seen:
            dropped += 1
            continue
        seen.add(row[key])
        kept.append(row)
    return kept, dropped


def write_csv(path: Path, columns: list[str], rows: Iterable[Row]) -> int:
    """csv writes None as an empty cell, so nulls stay empty."""
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
            count += 1
    return count


def invoices() -> Iterator[Row]:
    seed = json.loads(SEED_INVOICES.read_text(encoding="utf-8"))
    seed_numbers = {i["invoice_number"] for i in seed}
    for invoice in ZohoClient.from_env().invoices():
        yield zoho_invoice_row(invoice, seed_numbers)
    for invoice in seed:
        if invoice["books"] == "file":
            yield file_invoice_row(invoice)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def export_seed_files(out_dir: Path = OUT_DIR) -> dict[str, int]:
    """Write the two files that need only the local seed. Return the row counts."""
    refunds = [book_refund_row(r) for r in read_json(SEED_BOOK_REFUNDS)]
    created_at = {p["id"]: p["created_at"] for p in read_json(SEED_PAYMENTS)}
    answers = [answer_key_row(m, created_at) for m in read_json(ANSWER_KEY)["mismatches"]]
    return {
        "book_refunds.csv": write_csv(out_dir / "book_refunds.csv", BOOK_REFUND_COLUMNS, refunds),
        "answer_key.csv": write_csv(out_dir / "answer_key.csv", ANSWER_KEY_COLUMNS, answers),
    }


def export_api_files() -> dict[str, int]:
    """Write invoices, payments and settlements. Calls Zoho and a local ChaosBank."""
    load_dotenv(ROOT / ".env")
    invoice_rows = list(invoices())

    client_secret, admin_key = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    server, base_url = start_chaosbank(Settings(CLIENT_ID, client_secret, admin_key))
    try:
        httpx.post(f"{base_url}/chaos", json=FAULTS, headers={"X-Admin-Key": admin_key})
        http = httpx.Client(base_url=base_url, timeout=TIMEOUT_SECONDS)
        bank = ChaosBankClient(base_url, CLIENT_ID, client_secret, http=http)
        payments = list(bank.payments())
        settlements = list(bank.settlements())
    finally:
        server.should_exit = True

    payments_kept, payment_repeats = dedupe(payments, "id")
    settlements_kept, settlement_repeats = dedupe(settlements, "id")
    counts = {
        "invoices.csv": write_csv(OUT_DIR / "invoices.csv", INVOICE_COLUMNS, invoice_rows),
        "payments.csv": write_csv(OUT_DIR / "payments.csv", PAYMENT_COLUMNS, payments_kept),
        "settlements.csv": write_csv(
            OUT_DIR / "settlements.csv", SETTLEMENT_COLUMNS, settlements_kept
        ),
    }
    zoho_count = sum(1 for r in invoice_rows if r["source"] == "zoho_api")
    print(f"invoices from Zoho: {zoho_count}, from seed file: {len(invoice_rows) - zoho_count}")
    print(f"repeated rows dropped: payments {payment_repeats}, settlements {settlement_repeats}")
    return counts


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--seed-only", action="store_true", help="only book_refunds and answer_key, no API calls"
    )
    args = parser.parse_args(argv)

    counts = {} if args.seed_only else export_api_files()
    counts.update(export_seed_files())
    for name, count in counts.items():
        print(f"{name}: {count} rows")


if __name__ == "__main__":
    main()

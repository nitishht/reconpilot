"""Public results page. Every number on it is read from the files in results/.

Run locally:  uvicorn reconpilot.web.app:app --reload
"""

import json
from html import escape
from pathlib import Path
from string import Template
from typing import Any

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

Row = dict[str, Any]

RESULTS_DIR = Path(__file__).resolve().parents[3] / "results"
PAGE = Path(__file__).with_name("index.html")
SURVIVAL_FILE = "survival_2026-12-23_67a8e0b.json"
RECON_FILE = "recon_score_2026-12-26.json"
FINDINGS_FILE = "recon_findings_2026-12-26.json"


def load_results(results_dir: Path) -> dict[str, Row]:
    files = {
        "survival": SURVIVAL_FILE,
        "recon_score": RECON_FILE,
        "recon_findings": FINDINGS_FILE,
    }
    return {
        key: json.loads((results_dir / name).read_text(encoding="utf-8"))
        for key, name in files.items()
    }


def rupees(paise: int) -> str:
    """12345678 paise -> ₹1,23,456.78 (Indian grouping: last 3 digits, then pairs)."""
    whole, cents = divmod(paise, 100)
    head, tail = str(whole)[:-3], str(whole)[-3:]
    pairs = []
    while head:
        pairs.insert(0, head[-2:])
        head = head[:-2]
    return f"₹{','.join([*pairs, tail])}.{cents:02d}"


def label(kind: str) -> str:
    return escape(kind.replace("_", " ").capitalize())


def count_cell(name: str, count: int) -> str:
    """Missed and false alarm counts turn red only when there is something wrong."""
    css = "num bad" if count else "num"
    return f'<td role="cell" class="{css}" data-label="{name}">{count}</td>'


def example_cell(example: Row | None) -> str:
    if example is None:
        return '<td role="cell" class="example" data-label="Example">None</td>'
    number, payment = escape(example["invoice_number"]), escape(example["payment_id"])
    return (
        '<td role="cell" class="example" data-label="Example">'
        f"<code>{number}</code><code>{payment}</code>"
        f'<span class="num">{rupees(example["value_paise"])}</span></td>'
    )


def finding_rows(score: dict[str, Row], findings: dict[str, Row]) -> str:
    """One table row per mismatch type: score, value and one example record."""
    rows = []
    for kind, s in score.items():
        found = findings[kind]
        rows.append(
            '<tr role="row">'
            f'<th role="rowheader" scope="row"><span class="pill {escape(kind)}">'
            f"{label(kind)}</span></th>"
            f"{example_cell(found['example'])}"
            f'<td role="cell" class="num good" data-label="Found">{s["tp"]} of '
            f"{s['tp'] + s['fn']}</td>"
            f"{count_cell('Missed', s['fn'])}{count_cell('False alarms', s['fp'])}"
            f'<td role="cell" class="num" data-label="Value">{rupees(found["value_paise"])}</td>'
            "</tr>"
        )
    return "\n".join(rows)


def value_rules(rules: dict[str, str]) -> str:
    items = [f"<div><dt>{label(k)}</dt><dd>{escape(text)}</dd></div>" for k, text in rules.items()]
    return "\n".join(items)


def fault_text(faults: Row) -> str:
    labels = {
        "rate_401": "expired token (401)",
        "rate_429": "rate limit (429)",
        "rate_500": "server error (500)",
        "rate_timeout": "timeout",
        "rate_duplicate": "repeated rows",
    }
    return ", ".join(f"{label} {faults[key]:.0%}" for key, label in labels.items())


def render_page(results: dict[str, Row]) -> str:
    survival, recon = results["survival"], results["recon_score"]
    findings = results["recon_findings"]
    simple, ours = survival["summary"]["simple"], survival["summary"]["ours"]
    values = {
        "ours_kept": ours["kept_percent"],
        "ours_complete": ours["complete_runs"],
        "ours_runs": ours["runs"],
        "simple_kept": simple["kept_percent"],
        "simple_complete": simple["complete_runs"],
        "simple_runs": simple["runs"],
        "total_rows": survival["total_rows"],
        "faults": fault_text(survival["faults"]),
        "survival_date": survival["date"],
        "found": recon["total"]["tp"],
        "planted": recon["total"]["planted"],
        "missed": recon["total"]["fn"],
        "false_alarms": recon["total"]["fp"],
        "recon_date": recon["date"],
        "type_count": len(recon["by_type"]),
        "payments_checked": findings["rows_checked"]["payments"],
        "invoices_checked": findings["rows_checked"]["invoices"],
        "total_value": rupees(findings["total"]["value_paise"]),
    }
    safe = {key: escape(str(value)) for key, value in values.items()}
    page = Template(PAGE.read_text(encoding="utf-8"))
    return page.substitute(
        safe,
        finding_rows=finding_rows(recon["by_type"], findings["by_type"]),
        value_rules=value_rules(findings["value_rules"]),
        missed_total=count_cell("Missed", recon["total"]["fn"]),
        false_total=count_cell("False alarms", recon["total"]["fp"]),
    )


def create_app(results_dir: Path = RESULTS_DIR) -> FastAPI:
    results = load_results(results_dir)  # a missing file stops the app at start, not later
    page = render_page(results)
    app = FastAPI(title="ReconPilot results")

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return page

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/results")
    def api_results() -> dict[str, Row]:
        return results

    return app


app = create_app()

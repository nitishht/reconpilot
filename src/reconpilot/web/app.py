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


def amount(paise: int) -> str:
    """12345678 paise -> 1,23,456.78 (Indian grouping: last 3 digits, then pairs)."""
    whole, cents = divmod(paise, 100)
    head, tail = str(whole)[:-3], str(whole)[-3:]
    pairs = []
    while head:
        pairs.insert(0, head[-2:])
        head = head[:-2]
    return f"{','.join([*pairs, tail])}.{cents:02d}"


def rupees(paise: int) -> str:
    return "₹" + amount(paise)


def label(kind: str) -> str:
    return escape(kind.replace("_", " ").capitalize())


def stamp(ok: bool) -> str:
    return f'<span class="stamp {"ok" if ok else "no"}">{"Matched" if ok else "Unmatched"}</span>'


def tick(ok: bool) -> str:
    """The auditor's mark: a tick when the count agrees, a cross when it does not."""
    if ok:
        return '<span class="tick ok" role="img" aria-label="agrees">✓</span>'
    return '<span class="tick no" role="img" aria-label="does not agree">✗</span>'


def example_text(example: Row | None) -> str:
    if example is None:
        return ""
    number, payment = escape(example["invoice_number"]), escape(example["payment_id"])
    value = rupees(example["value_paise"])
    return f'<span class="ref">e.g. {number} <span>{payment}</span> <span>{value}</span></span>'


def ledger_rows(by_type: dict[str, Row], rules: dict[str, str]) -> str:
    """One line per type. The value goes in the money column or the records column."""
    rows = []
    for kind, found in by_type.items():
        value = amount(found["value_paise"])
        money, records = (value, "") if found["gap"] == "money" else ("", value)
        rows.append(
            f'<tr><th scope="row"><span class="entry"><b>{label(kind)}</b>'
            f"{stamp(found['count'] == 0)}</span>"
            f'<span class="rule">{int(found["count"])} entries. Value: '
            f"{escape(rules[kind])}</span>{example_text(found['example'])}</th>"
            f"<td>{money}</td><td>{records}</td></tr>"
        )
    return "\n".join(rows)


def bad_if(count: int) -> str:
    """Missed and false alarm counts turn red only when there is something wrong."""
    return f'<td class="no">{count}</td>' if count else f"<td>{count}</td>"


def agrees(score: Row) -> bool:
    return score["fn"] == 0 and score["fp"] == 0


def audit_rows(by_type: dict[str, Row]) -> str:
    return "\n".join(
        f'<tr><th scope="row">{label(kind)}</th><td>{s["tp"] + s["fn"]}</td><td>{s["tp"]}</td>'
        f"{bad_if(s['fn'])}{bad_if(s['fp'])}<td>{tick(agrees(s))}</td></tr>"
        for kind, s in by_type.items()
    )


def run_rows(runs: list[Row]) -> str:
    """One line per test run: the rows each client kept."""
    kept: dict[int, dict[str, Row]] = {}
    for run in runs:
        kept.setdefault(run["seed"], {})[run["client"]] = run
    rows = []
    for seed, clients in kept.items():
        cells = "".join(
            f"<td>{clients[name]['unique_rows']} {tick(clients[name]['complete'])}</td>"
            for name in ("ours", "simple")
        )
        rows.append(f'<tr><th scope="row">Run {seed}</th>{cells}</tr>')
    return "\n".join(rows)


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
    checked, flagged = findings["rows_checked"]["payments"], findings["payments_flagged"]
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
        "recon_date": recon["date"],
        "payments_checked": checked,
        "payments_flagged": flagged,
        "payments_reconciled": checked - flagged,
        "invoices_checked": findings["rows_checked"]["invoices"],
        "total_value": rupees(findings["total"]["value_paise"]),
        "money_gap": amount(findings["total"]["money_gap_paise"]),
        "records_gap": amount(findings["total"]["records_gap_paise"]),
    }
    safe = {key: escape(str(value)) for key, value in values.items()}
    page = Template(PAGE.read_text(encoding="utf-8"))
    return page.substitute(
        safe,
        ledger_rows=ledger_rows(findings["by_type"], findings["value_rules"]),
        audit_rows=audit_rows(recon["by_type"]),
        run_rows=run_rows(survival["runs"]),
        missed_total=bad_if(recon["total"]["fn"]),
        false_total=bad_if(recon["total"]["fp"]),
        audit_stamp=stamp(agrees(recon["total"])),
        matched_stamp=stamp(True),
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

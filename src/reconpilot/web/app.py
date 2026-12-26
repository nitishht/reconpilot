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


def load_results(results_dir: Path) -> dict[str, Row]:
    files = {"survival": SURVIVAL_FILE, "recon_score": RECON_FILE}
    return {
        key: json.loads((results_dir / name).read_text(encoding="utf-8"))
        for key, name in files.items()
    }


def score_rows(by_type: dict[str, Row]) -> str:
    """One table row per mismatch type."""
    rows = []
    for name, s in by_type.items():
        label = escape(name.replace("_", " ").capitalize())
        cells = [s["tp"] + s["fn"], s["tp"], s["fn"], s["fp"]]  # planted, found, missed, false
        numbers = "".join(f"<td>{int(n)}</td>" for n in cells)
        rows.append(f'<tr><th scope="row">{label}</th>{numbers}</tr>')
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
    }
    safe = {key: escape(str(value)) for key, value in values.items()}
    page = Template(PAGE.read_text(encoding="utf-8"))
    return page.substitute(safe, score_rows=score_rows(recon["by_type"]))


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

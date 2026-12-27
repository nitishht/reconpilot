"""The case study at /, the accountant's workspace at /app, and the agent's endpoints.

Every number on the case study is read from the files in results/.

Run locally:  uvicorn reconpilot.web.app:app --reload --env-file .env
"""

import json
from dataclasses import asdict
from datetime import date
from html import escape
from pathlib import Path
from string import Template
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from reconpilot.agent.data import load
from reconpilot.agent.llm import is_configured
from reconpilot.agent.loop import run_agent
from reconpilot.agent.tools import DRAFTS
from reconpilot.clients.base import ApiError
from reconpilot.money import rupees
from reconpilot.web.security import (
    ASKS_PER_DAY,
    ASKS_PER_HOUR,
    DAY,
    HOUR,
    RateLimit,
    check_admin,
    visitor_ip,
)

Row = dict[str, Any]

RESULTS_DIR = Path(__file__).resolve().parents[3] / "results"
WEB_DIR = Path(__file__).parent
PAGE = WEB_DIR / "index.html"
WORKSPACE_PAGE = WEB_DIR / "app.html"
SURVIVAL_FILE = "survival_2026-12-23_67a8e0b.json"
RECON_FILE = "recon_score_2026-12-26.json"
FINDINGS_FILE = "recon_findings_2026-12-26.json"
EVAL_FILE = "eval_2026-12-27_383560e_gemini-3.5-flash-lite.json"
RESULTS_URL = "https://github.com/nitishht/reconpilot/blob/main/results"


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=300)


def load_results(results_dir: Path) -> dict[str, Row]:
    files = {
        "survival": SURVIVAL_FILE,
        "recon_score": RECON_FILE,
        "recon_findings": FINDINGS_FILE,
        "agent_eval": EVAL_FILE,
    }
    return {
        key: json.loads((results_dir / name).read_text(encoding="utf-8"))
        for key, name in files.items()
    }


# kind: (name, what went wrong, which two records disagree)
TYPE_TEXT = {
    "amount_mismatch": (
        "Amount mismatch",
        "Customer paid less than the invoice.",
        "Books and payments",
    ),
    "duplicate_payment": (
        "Duplicate payment",
        "Same invoice paid twice; the books show one.",
        "Books and payments",
    ),
    "fee_mismatch": (
        "Fee mismatch",
        "Bank took more than the agreed fee.",
        "Payments and bank",
    ),
    "missing_settlement": (
        "Missing settlement",
        "Payment captured, never reached the bank.",
        "Payments and bank",
    ),
    "paid_no_invoice": (
        "Paid, no invoice",
        "Money arrived for an invoice the books don't have.",
        "Books and payments",
    ),
    "refund_not_in_books": (
        "Refund not in books",
        "Refund went out; the books never recorded it.",
        "Books and payments",
    ),
}


def nice_date(iso: str) -> str:
    """2026-12-26 -> 26 Dec 2026"""
    day = date.fromisoformat(iso)
    return f"{day.day} {day:%b %Y}"


def exception_rows(by_type: dict[str, Row]) -> str:
    """One line per mismatch type, with one example record."""
    rows = []
    for kind, found in by_type.items():
        name, why, between = TYPE_TEXT[kind]
        example = found["example"] or {"invoice_number": "", "payment_id": ""}
        rows.append(
            f'<tr class="{kind}" tabindex="0" aria-selected="false">'
            f'<td><div class="reason"><i aria-hidden="true"></i><div><b>{name}</b>'
            f"<span>{why}</span></div></div></td>"
            f'<td class="ids"><code>{escape(example["invoice_number"])}</code>'
            f"<code>{escape(example['payment_id'])}</code></td>"
            f'<td class="where">{between}</td><td class="num">{found["count"]}</td>'
            f'<td class="num"><b>{rupees(found["value_paise"])}</b></td></tr>'
        )
    return "\n".join(rows)


def value_rules(rules: dict[str, str]) -> str:
    return "; ".join(f"{TYPE_TEXT[kind][0]}: {escape(text)}" for kind, text in rules.items()) + "."


def bad_if(count: int) -> str:
    """Missed and false alarm counts turn red only when there is something wrong."""
    return f'<td class="bad">{count}</td>' if count else f"<td>{count}</td>"


def score_rows(by_type: dict[str, Row]) -> str:
    return "\n".join(
        f"<tr><td>{TYPE_TEXT[kind][0]}</td><td>{s['tp'] + s['fn']}</td><td>{s['tp']}</td>"
        f"{bad_if(s['fn'])}{bad_if(s['fp'])}</tr>"
        for kind, s in by_type.items()
    )


def run_rows(survival: Row) -> str:
    """One box per test run, filled by the share of rows that client kept."""
    total = survival["total_rows"]
    rows = []
    for client, name in [("ours", "ReconPilot client"), ("simple", "Simple client")]:
        kept = [r["unique_rows"] for r in survival["runs"] if r["client"] == client]
        boxes = "".join(
            f'<div class="cell{"" if n == total else " partial"}" title="Run {i}: {n} of {total} '
            f'rows"><b style="height:{100 * n / total:.0f}%"></b></div>'
            for i, n in enumerate(kept, start=1)
        )
        numbers = ", ".join(str(n) for n in kept)
        percent = survival["summary"][client]["kept_percent"]
        rows.append(
            f'<span class="label">{name}</span><div class="cells" role="img" '
            f'aria-label="{name}: rows kept per run, of {total}: {numbers}">{boxes}</div>'
            f'<span class="pct">{percent}%</span>'
        )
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
        "survival_date": nice_date(survival["date"]),
        "found": recon["total"]["tp"],
        "planted": recon["total"]["planted"],
        "false_alarms": recon["total"]["fp"],
        "recon_date": nice_date(recon["date"]),
        "payments_checked": checked,
        "payments_flagged": flagged,
        "payments_reconciled": checked - flagged,
        "total_value": rupees(findings["total"]["value_paise"]),
        "money_gap": rupees(findings["total"]["money_gap_paise"]),
        "records_gap": rupees(findings["total"]["records_gap_paise"]),
        "eval_passed": results["agent_eval"]["total"]["passed"],
        "eval_questions": results["agent_eval"]["total"]["questions"],
        "eval_url": f"{RESULTS_URL}/{EVAL_FILE}",
    }
    safe = {key: escape(str(value)) for key, value in values.items()}
    page = Template(PAGE.read_text(encoding="utf-8"))
    return page.substitute(
        safe,
        exception_rows=exception_rows(findings["by_type"]),
        value_rules=value_rules(findings["value_rules"]),
        score_rows=score_rows(recon["by_type"]),
        run_rows=run_rows(survival),
        missed_total=bad_if(recon["total"]["fn"]),
        false_total=bad_if(recon["total"]["fp"]),
    )


def queue_row(m: Row) -> str:
    """One exception. A click asks the agent about its invoice, or its payment if it has none."""
    ask_id = m["payment_id"] if m["mismatch_type"] == "paid_no_invoice" else m["invoice_number"]
    return (
        f'<li><button type="button" class="q-row {m["mismatch_type"]}" data-id="{escape(ask_id)}">'
        f'<i aria-hidden="true"></i><b>{TYPE_TEXT[m["mismatch_type"]][0]}</b>'
        f"<strong>{rupees(m['value_paise'])}</strong><span>{escape(m['detail'])}</span>"
        f"<span><code>{escape(m['invoice_number'])}</code> &nbsp;<code>{escape(m['payment_id'])}"
        f"</code> &nbsp;{nice_date(m['date'])}</span></button></li>"
    )


def queue_summary(mismatches: list[Row]) -> str:
    return f"{len(mismatches)} shown, {rupees(sum(m['value_paise'] for m in mismatches))}"


def filter_options(mismatches: list[Row]) -> str:
    """The total for each type is worked out here, so the page never adds up money."""
    options = [("", "All types", mismatches)]
    for kind, text in TYPE_TEXT.items():
        options.append((kind, text[0], [m for m in mismatches if m["mismatch_type"] == kind]))
    return "".join(
        f'<option value="{kind}" data-summary="{queue_summary(found)}">{name} ({len(found)})'
        "</option>"
        for kind, name, found in options
    )


def render_workspace(mismatches: list[Row]) -> str:
    by_value = sorted(mismatches, key=lambda m: -m["value_paise"])
    return Template(WORKSPACE_PAGE.read_text(encoding="utf-8")).substitute(
        count=len(mismatches),
        total_value=rupees(sum(m["value_paise"] for m in mismatches)),
        asks_per_hour=ASKS_PER_HOUR,
        filter_options=filter_options(mismatches),
        queue_rows="\n".join(queue_row(m) for m in by_value),
        all_summary=queue_summary(mismatches),
    )


def create_app(results_dir: Path = RESULTS_DIR) -> FastAPI:
    results = load_results(results_dir)  # a missing file stops the app at start, not later
    page = render_page(results)
    workspace_page = render_workspace(load().mismatches)
    app = FastAPI(title="ReconPilot")
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"))
    visitor_limit = RateLimit(
        ASKS_PER_HOUR,
        HOUR,
        f"You've asked {ASKS_PER_HOUR} questions this hour; try later.",
    )
    total_limit = RateLimit(
        ASKS_PER_DAY, DAY, "The agent has reached its daily question limit; try tomorrow."
    )

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return page

    @app.get("/app", response_class=HTMLResponse)
    def workspace() -> str:
        return workspace_page

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/results")
    def api_results() -> dict[str, Row]:
        return results

    @app.post("/ask")
    def ask(body: Question, request: Request) -> Row:
        # The visitor check comes first, so a blocked visitor cannot use up the total.
        visitor_limit.check(visitor_ip(request))
        total_limit.check("everyone")
        if not is_configured():
            raise HTTPException(503, "The agent is not set up on this server.")
        try:
            return asdict(run_agent(body.question))
        except ApiError as error:
            raise HTTPException(502, "The model did not answer. Try again later.") from error

    @app.get("/drafts")
    def list_drafts() -> list[Row]:
        return list(DRAFTS.values())

    # Only a person calls this. The agent has no tool for it.
    @app.post("/drafts/{draft_id}/approve")
    def approve_draft(draft_id: str, x_admin_token: str | None = Header(None)) -> Row:
        check_admin(x_admin_token)
        if draft_id not in DRAFTS:
            raise HTTPException(404, "No such draft.")
        DRAFTS[draft_id]["status"] = "approved"
        return DRAFTS[draft_id]

    return app


app = create_app()

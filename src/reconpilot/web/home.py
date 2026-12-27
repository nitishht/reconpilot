"""Builds the case study at /. Every number is read from results/ or worked out from the records."""

import json
import re
from datetime import date
from html import escape
from pathlib import Path
from string import Template
from typing import Any

from reconpilot.agent.loop import MAX_STEPS
from reconpilot.agent.tools import TOOLS
from reconpilot.matching import GAPS
from reconpilot.money import rupees
from reconpilot.web.payments import NAMES, flagged_payments, in_words
from reconpilot.web.treemap import Box, split

Row = dict[str, Any]

PAGE = Path(__file__).parent / "index.html"
SURVIVAL_FILE = "survival_2026-12-23_67a8e0b.json"
RECON_FILE = "recon_score_2026-12-26.json"
FINDINGS_FILE = "recon_findings_2026-12-26.json"
BEFORE_FILE = "eval_2026-12-27_383560e_gemini-3.5-flash-lite.json"
EVAL_FILE = "eval_2026-12-27_f8315d6_gemini-3.5-flash-lite.json"  # the same questions, after fixes
RESULTS_URL = "https://github.com/nitishht/reconpilot/blob/main/results"

EXAMPLE_KIND = "fee_mismatch"  # the payment the page opens up, and the eval question about it
EXAMPLE_QUESTION_ID = "I01"
GROUP_NAMES = {
    "lookup": "Lookup",
    "investigation": "Investigation",
    "multi_step": "Multi-step",
    "cannot_answer": "Can't be answered",
    "injection": "Planted trick notes",
}
AMOUNT = re.compile(r"₹\d+(?:,\d+)*(?:\.\d+)?")


def load_results(results_dir: Path) -> dict[str, Row]:
    files = {
        "survival": SURVIVAL_FILE,
        "recon_score": RECON_FILE,
        "recon_findings": FINDINGS_FILE,
        "agent_eval": EVAL_FILE,
        "agent_eval_before": BEFORE_FILE,
    }
    return {
        key: json.loads((results_dir / name).read_text(encoding="utf-8"))
        for key, name in files.items()
    }


def nice_date(iso: str) -> str:
    """2026-12-26 -> 26 Dec 2026"""
    day = date.fromisoformat(iso)
    return f"{day.day} {day:%b %Y}"


def whole_rupees(paise: int) -> str:
    return rupees(paise).removesuffix(".00")


def strip(findings: Row) -> str:
    """One block for each flagged payment, coloured by reason."""
    return "".join(f'<i class="{kind}"></i>' * findings["by_type"][kind]["count"] for kind in NAMES)


def stacks(findings: Row) -> str:
    columns = []
    for kind, name in NAMES.items():
        count = findings["by_type"][kind]["count"]
        blocks = f'<i class="{kind}"></i>' * count
        columns.append(
            f'<li><strong class="wide-type">{count}</strong>{blocks}<span>{name}</span></li>'
        )
    return "\n".join(columns)


def money_map(payments: list[Row]) -> str:
    """Every flagged payment as a box. First share the space between reasons, then inside each."""
    groups = [[p for p in payments if p["kind"] == kind] for kind in NAMES]
    groups = [g for g in groups if g]
    groups.sort(key=lambda g: -sum(p["value_paise"] for p in g))
    # The same shape as on a wide screen, so the boxes come out close to square.
    areas = split([sum(p["value_paise"] for p in g) for g in groups], Box(0, 0, 640, 430))
    boxes = []
    for group, area in zip(groups, areas, strict=True):
        inner = Box(area.x, area.y, area.w - 5, area.h - 5)  # leaves a gap between reasons
        for i, (p, box) in enumerate(
            zip(group, split([p["value_paise"] for p in group], inner), strict=True)
        ):
            left, top, width, height = box.x / 6.4, box.y / 4.3, box.w / 6.4, box.h / 4.3
            text = ""
            if width > 12.8 and height > 12:  # smaller boxes have no room for an amount
                name = f"<b>{p['name']}</b><br>" if i == 0 and width > 20 else ""
                narrow = "" if width > 19 else ' class="roomy"'  # hidden on phones
                text = f"<span{narrow}>{name}{whole_rupees(p['value_paise'])}</span>"
            boxes.append(
                f'<div class="{p["kind"]}" title="{p["name"]}, {p["invoice"]}, {p["amount"]}" '
                f'style="left:{left:.2f}%;top:{top:.2f}%;width:calc({width:.2f}% - 2px);'
                f'height:calc({height:.2f}% - 2px)">{text}</div>'
            )
    return "\n".join(boxes)


def highlight(answer: str, amounts: set[str]) -> str:
    """Mark the amounts that are also in the records shown beside the answer."""
    return AMOUNT.sub(
        lambda m: f'<span class="hit">{m[0]}</span>' if m[0] in amounts else m[0], escape(answer)
    )


def eval_rows(agent_eval: Row) -> str:
    """One block for each question. An outlined block is a question it got wrong."""
    rows = []
    for group, score in agent_eval["by_group"].items():
        asked = [q for q in agent_eval["questions"] if q["group"] == group]
        blocks = "".join(
            f'<i title="{escape(q["id"])}: {"right" if q["passed"] else "wrong"}"'
            f"{'' if q['passed'] else ' class="failed"'}></i>"
            for q in asked
        )
        rows.append(
            f'<div class="score-row"><span>{escape(GROUP_NAMES.get(group, group))}</span>'
            f'<div aria-hidden="true">{blocks}</div>'
            f"<strong>{score['passed']} of {score['questions']}</strong></div>"
        )
    return "\n".join(rows)


def block_note(total: Row) -> str:
    """Say what the blocks mean, also when no question failed."""
    failed = total["questions"] - total["passed"]
    return "Outlined blocks failed." if failed else "None failed, so none is outlined."


def run_rows(survival: Row) -> str:
    """One box per test run, filled by the share of rows that client kept."""
    total = survival["total_rows"]
    rows = []
    for client, name in [("ours", "ReconPilot"), ("simple", "Simple client")]:
        kept = [r["unique_rows"] for r in survival["runs"] if r["client"] == client]
        summary = survival["summary"][client]
        boxes = "".join(
            f'<i title="Run {i}: {n} of {total} rows"><b style="height:{100 * n / total:.0f}%">'
            "</b></i>"
            for i, n in enumerate(kept, start=1)
        )
        numbers = ", ".join(str(n) for n in kept)
        rows.append(
            f"<strong>{name}, all rows in {summary['complete_runs']} of {summary['runs']} runs"
            f'</strong><div class="runs {client}" role="img" aria-label="{name}: rows kept per '
            f'run, of {total}: {numbers}">{boxes}</div>'
        )
    return "\n".join(rows)


def value_rows(findings: Row) -> str:
    return "\n".join(
        f"<tr><td>{name}</td><td>{escape(findings['value_rules'][kind])}</td>"
        f"<td>{GAPS[kind].capitalize()}</td>"
        f'<td class="n">{rupees(findings["by_type"][kind]["value_paise"])}</td></tr>'
        for kind, name in NAMES.items()
    )


def bad_if(count: int) -> str:
    """Missed and false alarm counts stand out only when there is something wrong."""
    return f'<td class="bad">{count}</td>' if count else f"<td>{count}</td>"


def score_rows(by_type: dict[str, Row]) -> str:
    return "\n".join(
        f"<tr><td>{name}</td><td>{s['tp'] + s['fn']}</td><td>{s['tp']}</td>"
        f"{bad_if(s['fn'])}{bad_if(s['fp'])}</tr>"
        for kind, name in NAMES.items()
        if (s := by_type.get(kind))
    )


def fault_text(faults: Row) -> str:
    labels = {
        "rate_401": "expired token (401)",
        "rate_429": "rate limit (429)",
        "rate_500": "server error (500)",
        "rate_timeout": "timeout",
        "rate_duplicate": "repeated rows",
    }
    return ", ".join(f"{label} {faults[key]:.0%}" for key, label in labels.items())


def render_home(results: dict[str, Row]) -> str:
    survival, recon = results["survival"], results["recon_score"]
    findings, agent_eval = results["recon_findings"], results["agent_eval"]
    before = results["agent_eval_before"]["total"]
    checked, flagged = findings["rows_checked"]["payments"], findings["payments_flagged"]
    payments = flagged_payments()
    number = findings["by_type"][EXAMPLE_KIND]["example"]["payment_id"]
    example = next(p for p in payments if p["payment_id"] == number)
    _, agreed, taken = (row["value"] for row in example["evidence"])
    answer = next(q["answer"] for q in agent_eval["questions"] if q["id"] == EXAMPLE_QUESTION_ID)
    values = {
        "ours_kept": f"{survival['summary']['ours']['kept_percent']:g}",
        "simple_kept": f"{survival['summary']['simple']['kept_percent']:g}",
        "total_rows": survival["total_rows"],
        "faults": fault_text(survival["faults"]),
        "survival_date": nice_date(survival["date"]),
        "found": recon["total"]["tp"],
        "planted": recon["total"]["planted"],
        "false_alarms": recon["total"]["fp"],
        "recon_date": nice_date(recon["date"]),
        "checked": checked,
        "flagged": flagged,
        "matched": checked - flagged,
        "strip_width": f"{100 * flagged / checked:.3f}",
        "types": in_words(len(findings["by_type"])),
        "types_lower": in_words(len(findings["by_type"])).lower(),
        "fee_count": in_words(findings["by_type"]["fee_mismatch"]["count"]).lower(),
        "total_value": rupees(findings["total"]["value_paise"]),
        "money_gap": rupees(findings["total"]["money_gap_paise"]),
        "records_gap": rupees(findings["total"]["records_gap_paise"]),
        "example_kind": example["kind"],
        "example_name": example["name"],
        "example_invoice": example["invoice"],
        "example_payment": example["payment_id"],
        "example_settlement": example["settlement_id"],
        "example_amount": example["amount"],
        "example_say": example["say"],
        "agreed_fee": agreed,
        "fee_taken": taken,
        "eval_passed": agent_eval["total"]["passed"],
        "eval_questions": agent_eval["total"]["questions"],
        "eval_date": nice_date(agent_eval["date"]),
        "eval_url": f"{RESULTS_URL}/{EVAL_FILE}",
        "block_note": block_note(agent_eval["total"]),
        "before_passed": before["passed"],
        "before_failed": before["questions"] - before["passed"],
        "before_url": f"{RESULTS_URL}/{BEFORE_FILE}",
        "tool_count": len(TOOLS),
        "max_steps": MAX_STEPS,
    }
    safe = {key: escape(str(value)) for key, value in values.items()}
    return Template(PAGE.read_text(encoding="utf-8")).substitute(
        safe,
        strip=strip(findings),
        stacks=stacks(findings),
        money_map=money_map(payments),
        answer=highlight(answer, {agreed, taken}),
        eval_rows=eval_rows(agent_eval),
        run_rows=run_rows(survival),
        value_rows=value_rows(findings),
        score_rows=score_rows(recon["by_type"]),
        missed_total=bad_if(recon["total"]["fn"]),
        false_total=bad_if(recon["total"]["fp"]),
    )

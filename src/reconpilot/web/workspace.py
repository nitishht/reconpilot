"""Builds the accountant's workspace at /app: the list of flagged payments, and data for the rest."""

import json
from html import escape
from pathlib import Path
from string import Template
from typing import Any

from reconpilot.web.payments import NAMES, flagged_payments

Row = dict[str, Any]
PAGE = Path(__file__).parent / "app.html"
FIRST_KIND = "fee_mismatch"  # the page opens on the smallest of these, as in the design


def list_item(p: Row) -> str:
    return (
        f'<li><button type="button" class="item" data-invoice="{escape(p["invoice"])}">'
        f'<i aria-hidden="true"></i><span>{p["amount"]}</span>'
        f'<span class="note" data-date="{p["date"]}">{p["date"]}</span></button></li>'
    )


def reason_list(kind: str, payments: list[Row]) -> str:
    items = "\n".join(list_item(p) for p in payments)
    return (
        f'<button type="button" class="reason" aria-expanded="false" data-kind="{kind}" '
        f'aria-controls="list-{kind}"><span>{NAMES[kind]}</span><span>{len(payments)}</span>'
        f'</button>\n<ul id="list-{kind}" hidden>\n{items}\n</ul>'
    )


def as_script_data(value: Any) -> str:
    """JSON that is safe inside a <script> tag: no "<", so it cannot close the tag."""
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def render_workspace(asks_per_hour: int) -> str:
    payments = flagged_payments()
    groups = [(kind, [p for p in payments if p["kind"] == kind]) for kind in NAMES]
    first = next(p for p in reversed(payments) if p["kind"] == FIRST_KIND)
    return Template(PAGE.read_text(encoding="utf-8")).substitute(
        count=len(payments),
        asks_per_hour=asks_per_hour,
        reasons="\n".join(reason_list(kind, rows) for kind, rows in groups if rows),
        dots="<i></i>" * len(payments),
        first=first["invoice"],
        payments=as_script_data(payments),
    )

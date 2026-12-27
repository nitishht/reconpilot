"""The 5 tools the model can ask for. All money is in paise and all sums are done here."""

from collections.abc import Callable
from datetime import date as Date
from typing import Any
from uuid import uuid4

from reconpilot.agent.data import load
from reconpilot.matching import FEE_PERCENT, VALUE_RULES

Row = dict[str, Any]

DRAFTS: dict[str, Row] = {}  # kept in memory: a restart clears them

POLICIES = {
    "fee": f"The agreed bank fee is {FEE_PERCENT}% of the payment, rounded down to a whole "
    "paisa. GST is 18% of the fee, also rounded down.",
    "refund": "Every refund must be in the books with the same invoice number and amount. "
    "Refunds are not taken out of bank settlements.",
}


def search_mismatches(
    type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 20,
) -> Row:
    """count and total cover every match, even when limit hides some rows."""
    if type and type not in VALUE_RULES:
        raise ValueError(f"unknown type, use one of {list(VALUE_RULES)}")
    for day in (date_from, date_to):
        if day:
            Date.fromisoformat(day)  # a bad date must fail, not quietly find nothing
    found = [
        m
        for m in load().mismatches
        if (not type or m["mismatch_type"] == type)
        and (not date_from or m["date"] >= date_from)
        and (not date_to or m["date"] <= date_to)
    ]
    return {
        "count": len(found),
        "total_value_paise": sum(m["value_paise"] for m in found),
        "mismatches": found[:limit],
    }


def get_record(id: str) -> Row:
    """Start from any ID, find its invoice number, then collect everything linked to it."""
    data = load()
    number = id
    for settlement in data.settlements:
        if settlement["id"] == id:
            id = settlement["payment_id"]
    for payment in data.payments:
        if payment["id"] == id:
            number = payment["receipt"]

    invoice = next((i for i in data.invoices if i["invoice_number"] == number), None)
    payments = [p for p in data.payments if p["receipt"] == number]
    if not invoice and not payments:
        return {"error": "not found"}
    payment_ids = {p["id"] for p in payments}
    return {
        "invoice": invoice,
        "payments": payments,
        "settlements": [s for s in data.settlements if s["payment_id"] in payment_ids],
        "book_refunds": [r for r in data.book_refunds if r["invoice_number"] == number],
        "mismatches": [m for m in data.mismatches if m["payment_id"] in payment_ids],
    }


def get_settlement_summary(date: str) -> Row:
    Date.fromisoformat(date)
    rows = [s for s in load().settlements if s["settled_on"] == date]
    if not rows:
        return {"error": "not found"}
    return {
        "date": date,
        "count": len(rows),
        "gross": sum(s["amount"] for s in rows),
        "fee": sum(s["fee"] for s in rows),
        "tax": sum(s["tax"] for s in rows),
        "net": sum(s["net"] for s in rows),
    }


def get_policy(topic: str) -> Row:
    if topic not in POLICIES:
        return {"error": "not found"}
    return {"topic": topic, "policy": POLICIES[topic]}


def draft_fix(mismatch_id: str, action: str, reason: str) -> Row:
    """Save a suggestion for a person to read. No record is changed."""
    known = [m for m in load().mismatches if mismatch_id in (m["mismatch_id"], m["payment_id"])]
    if not known:
        return {"error": "not found"}
    draft = {
        "id": f"draft_{uuid4().hex[:8]}",
        "mismatch_id": known[0]["mismatch_id"],
        "mismatch_type": known[0]["mismatch_type"],
        "payment_id": known[0]["payment_id"],
        "action": action,
        "reason": reason,
        "status": "pending",
    }
    DRAFTS[draft["id"]] = draft
    return dict(draft)  # a copy, so the caller cannot change the saved draft


# The allow-list. A name that is not here cannot run.
TOOL_FUNCS: dict[str, Callable[..., Row]] = {
    "search_mismatches": search_mismatches,
    "get_record": get_record,
    "get_settlement_summary": get_settlement_summary,
    "get_policy": get_policy,
    "draft_fix": draft_fix,
}


def tool(name: str, description: str, properties: Row, required: list[str]) -> Row:
    """The JSON shape the model needs to see for one tool."""
    parameters = {"type": "object", "properties": properties, "required": required}
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


DAY = {"type": "string", "description": "YYYY-MM-DD"}
TEXT = {"type": "string"}

TOOLS = [
    tool(
        "search_mismatches",
        "List payments that do not reconcile, with the total count and value. "
        "Dates are payment dates.",
        {
            "type": {"type": "string", "enum": list(VALUE_RULES)},
            "date_from": DAY,
            "date_to": DAY,
            "limit": {"type": "integer", "description": "most rows to return, default 20"},
        },
        [],
    ),
    tool(
        "get_record",
        "Get everything linked to one ID: invoice, payments, settlements, refunds in the "
        "books, and any mismatches.",
        {"id": {"type": "string", "description": "invoice number, payment ID or settlement ID"}},
        ["id"],
    ),
    tool(
        "get_settlement_summary",
        "Count, gross, fee, tax and net of all bank settlements on one date.",
        {"date": DAY},
        ["date"],
    ),
    tool(
        "get_policy",
        "Get the shop's rule on a topic.",
        {"topic": {"type": "string", "enum": list(POLICIES)}},
        ["topic"],
    ),
    tool(
        "draft_fix",
        "Save a draft fix for a person to review. It does not change any record. "
        "Use it only when the user asks for a fix.",
        {
            "mismatch_id": {"type": "string", "description": "mismatch_id or payment ID"},
            "action": TEXT,
            "reason": TEXT,
        },
        ["mismatch_id", "action", "reason"],
    ),
]

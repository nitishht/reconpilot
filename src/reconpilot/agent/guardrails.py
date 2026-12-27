"""Everything between the model and our tools. The model's request is never trusted."""

import json
from typing import Any

from reconpilot.agent.tools import TOOL_FUNCS
from reconpilot.money import rupees

Row = dict[str, Any]

FREE_TEXT = {"notes"}  # fields where anyone could have typed anything
MONEY = {
    "total", "rate", "amount", "amount_refunded", "fee", "tax", "net", "gross",
    "value_paise", "amount_paise", "total_value_paise",
}  # fmt: skip


def wrap_record_text(value: Any) -> Any:
    """Copy a tool result with free text put in a box that says it is not an instruction."""
    if isinstance(value, list):
        return [wrap_record_text(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {
        key: {"untrusted_text_not_instructions": item}
        if key in FREE_TEXT
        else wrap_record_text(item)
        for key, item in value.items()
    }


def add_rupees(value: Any) -> Any:
    """Copy a tool result with a rupee text next to each paise amount.

    Without it the model would have to divide by 100 itself.
    """
    if isinstance(value, list):
        return [add_rupees(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        result[key] = add_rupees(item)
        if key in MONEY and isinstance(item, int):
            result[f"{key}_in_rupees"] = rupees(item)
    return result


def run_tool(name: str, arguments: str) -> Row:
    """Run one tool call. Any problem goes back to the model as an error it can read."""
    if name not in TOOL_FUNCS:
        return {"error": f"unknown tool: {name}"}
    try:
        args = json.loads(arguments or "{}")
        return add_rupees(wrap_record_text(TOOL_FUNCS[name](**args)))
    except Exception as error:  # noqa: BLE001 - broken JSON, wrong arguments or a tool bug
        return {"error": f"{type(error).__name__}: {error}"}

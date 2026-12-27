"""Checks and tidies the model's answer before a person sees it."""

import re
from functools import cache

from reconpilot.agent.data import load
from reconpilot.matching import TYPE_NAMES

# "order_id" and "cust_id" are field names, not IDs, so they are skipped.
RECORD_ID = re.compile(r"\b(?:INV-\w+|(?:pay|setl|rfnd|order|cust)_(?!id\b)[A-Za-z0-9]+)")
RECORDS_HEADING = re.compile(r"^\W*(records?|record ids?|ids?) used\b", re.IGNORECASE)
LIST_LINE = re.compile(r"^\s*([-*•]|\d+[.)])\s")


@cache  # the records never change while the app runs
def known_ids() -> frozenset[str]:
    data = load()
    ids = {i["invoice_number"] for i in data.invoices} | {i["customer_id"] for i in data.invoices}
    for payment in data.payments:
        ids |= {payment["id"], payment["order_id"], payment["receipt"]}
    ids |= {s["id"] for s in data.settlements}
    ids |= {r["reference_number"] for r in data.book_refunds}
    return frozenset(ids)


def check_ids(answer: str) -> tuple[list[str], list[str]]:
    """Split the IDs in the answer into real ones and ones that are in no record."""
    ids = list(dict.fromkeys(RECORD_ID.findall(answer)))  # no repeats, same order
    real = [i for i in ids if i in known_ids()]
    return real, [i for i in ids if i not in known_ids()]


def remove_thoughts(text: str) -> str:
    """Gemma writes its private thinking before the answer, as <thought>...</thought>."""
    return re.sub(r"<thought>.*?(</thought>|$)", "", text, flags=re.DOTALL).strip()


def remove_records_section(text: str) -> str:
    """Drop a "Records used" heading and the list under it. The page shows its own list."""
    kept = []
    in_section = False
    for line in text.splitlines():
        if RECORDS_HEADING.match(line):
            in_section = True
        elif line.strip() and not LIST_LINE.match(line):
            in_section = False  # normal text again
        if not in_section:
            kept.append(line)
    return "\n".join(kept).strip()


def use_plain_words(text: str) -> str:
    """fee_mismatch:pay_x -> pay_x, and fee_mismatch -> fee mismatch."""
    for key, name in TYPE_NAMES.items():
        text = re.sub(rf"\b{key}:(?=pay_)", "", text)
        text = re.sub(rf"\b{key}\b", name, text)
    return text


def clean_answer(text: str) -> str:
    # If the list of records is all there is, it is the answer, so keep it.
    return use_plain_words(remove_records_section(text) or text)

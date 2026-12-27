import pytest

from reconpilot.agent import loop
from reconpilot.agent.answers import check_ids, clean_answer
from reconpilot.agent.data import load
from reconpilot.matching import TYPE_NAMES, VALUE_RULES

REAL = load().mismatches[0]


def answer_with(monkeypatch: pytest.MonkeyPatch, text: str) -> loop.AgentResult:
    monkeypatch.setattr(loop, "call_model", lambda _: {"role": "assistant", "content": text})
    return loop.run_agent("Hi")


def test_real_and_invented_ids_are_separated(monkeypatch: pytest.MonkeyPatch) -> None:
    text = f"`{REAL['payment_id']}` ({REAL['invoice_number']}), pay_Invented123, INV-999999."
    result = answer_with(monkeypatch, text)
    assert result.verified_ids == [REAL["payment_id"], REAL["invoice_number"]]
    assert result.unverified_ids == ["pay_Invented123", "INV-999999"]


def test_every_kind_of_real_id_is_verified() -> None:
    data = load()
    ids = [
        data.invoices[0]["invoice_number"],
        data.invoices[0]["customer_id"],
        data.payments[0]["id"],
        data.payments[0]["order_id"],
        data.settlements[0]["id"],
        data.book_refunds[0]["reference_number"],
    ]
    assert check_ids(" ".join(ids)) == (ids, [])


def test_repeated_ids_and_field_names_do_not_count() -> None:
    number = REAL["invoice_number"]
    assert check_ids(f"{number} and {number}, order_id, cust_id, payment_id") == ([number], [])


def test_records_used_is_removed_but_its_ids_are_still_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = (
        f"It has a fee mismatch.\n\n**Records used:**\n- Invoice: {REAL['invoice_number']}\n\nBye."
    )
    result = answer_with(monkeypatch, text)
    assert result.answer == "It has a fee mismatch.\n\nBye."
    assert result.verified_ids == [REAL["invoice_number"]]


def test_a_normal_list_is_kept() -> None:
    text = "Two records:\n- INV-000001\n- INV-000002"
    assert clean_answer(text) == text
    assert clean_answer("Records used: INV-000001") == "Records used: INV-000001"


def test_internal_keys_never_reach_the_user() -> None:
    assert set(TYPE_NAMES) == set(VALUE_RULES)
    for m in load().mismatches:
        cleaned = clean_answer(f"Flagged as {m['mismatch_type']} (`{m['mismatch_id']}`).")
        name = TYPE_NAMES[m["mismatch_type"]]
        assert cleaned == f"Flagged as {name} (`{m['payment_id']}`)."

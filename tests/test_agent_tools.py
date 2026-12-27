import json
from copy import deepcopy
from pathlib import Path

import pytest

from reconpilot.agent import guardrails, tools
from reconpilot.agent.data import load
from reconpilot.agent.guardrails import run_tool, wrap_record_text
from reconpilot.matching import VALUE_RULES
from reconpilot.money import rupees
from reconpilot.web.home import FINDINGS_FILE

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def first(kind: str) -> dict:
    return next(m for m in load().mismatches if m["mismatch_type"] == kind)


@pytest.fixture(autouse=True)
def no_drafts() -> None:
    tools.DRAFTS.clear()


def test_the_agent_sees_the_same_mismatches_as_the_results_page() -> None:
    findings = json.loads((ROOT / "results" / FINDINGS_FILE).read_text(encoding="utf-8"))
    found = tools.search_mismatches()
    assert found["count"] == findings["total"]["count"]
    assert found["total_value_paise"] == findings["total"]["value_paise"]


def test_search_counts_and_adds_up_all_matches_even_when_limited() -> None:
    everything = tools.search_mismatches(type="missing_settlement")
    limited = tools.search_mismatches(type="missing_settlement", limit=2)
    assert len(limited["mismatches"]) == 2
    assert limited["count"] == everything["count"] == len(everything["mismatches"])
    assert limited["total_value_paise"] == sum(m["value_paise"] for m in everything["mismatches"])
    assert all(m["settlement_id"] is None for m in everything["mismatches"])


def test_search_by_date_includes_both_ends() -> None:
    day = first("fee_mismatch")["date"]
    found = tools.search_mismatches(date_from=day, date_to=day)["mismatches"]
    assert first("fee_mismatch") in found
    assert {m["date"] for m in found} == {day}


def test_search_rejects_a_bad_type_or_date() -> None:
    with pytest.raises(ValueError):
        tools.search_mismatches(type="nonsense")
    with pytest.raises(ValueError):
        tools.search_mismatches(date_from="last Tuesday")


def test_record_of_a_duplicate_has_two_payments() -> None:
    record = tools.get_record(first("duplicate_payment")["invoice_number"])
    assert len(record["payments"]) == 2
    assert len(record["settlements"]) == 2


def test_record_is_the_same_from_any_of_its_ids() -> None:
    m = first("fee_mismatch")
    record = tools.get_record(m["invoice_number"])
    assert record["mismatches"] == [m]
    assert tools.get_record(m["payment_id"]) == record
    assert tools.get_record(m["settlement_id"]) == record


def test_record_without_an_invoice_and_unknown_record() -> None:
    record = tools.get_record(first("paid_no_invoice")["payment_id"])
    assert record["invoice"] is None
    assert len(record["payments"]) == 1
    assert tools.get_record("INV-999999") == {"error": "not found"}


def test_settlement_summary_adds_up() -> None:
    day = load().settlements[0]["settled_on"]
    summary = tools.get_settlement_summary(day)
    assert summary["count"] == sum(s["settled_on"] == day for s in load().settlements)
    assert summary["net"] == summary["gross"] - summary["fee"] - summary["tax"]
    assert tools.get_settlement_summary("2020-01-01") == {"error": "not found"}


def test_policy() -> None:
    assert "2%" in tools.get_policy("fee")["policy"]
    assert "books" in tools.get_policy("refund")["policy"]
    assert tools.get_policy("holidays") == {"error": "not found"}


def test_draft_fix_saves_a_pending_draft_and_changes_no_record() -> None:
    before = deepcopy(load())
    m = first("refund_not_in_books")
    draft = tools.draft_fix(m["payment_id"], "record the refund", "missing in the books")
    assert draft["status"] == "pending"
    assert draft["mismatch_id"] == m["mismatch_id"]
    assert tools.DRAFTS == {draft["id"]: draft}
    assert load() == before


def test_draft_fix_needs_a_real_mismatch() -> None:
    assert tools.draft_fix("pay_unknown", "refund", "because") == {"error": "not found"}
    assert tools.DRAFTS == {}


def test_every_tool_has_a_definition_and_none_can_approve() -> None:
    names = [t["function"]["name"] for t in tools.TOOLS]
    assert names == list(tools.TOOL_FUNCS)
    assert len(names) == 5
    assert not any("approve" in name for name in names)
    kinds = tools.TOOLS[0]["function"]["parameters"]["properties"]["type"]["enum"]
    assert kinds == list(VALUE_RULES)


def test_run_tool_returns_errors_instead_of_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> dict:
        raise RuntimeError("boom")

    monkeypatch.setitem(guardrails.TOOL_FUNCS, "get_policy", broken)
    assert run_tool("get_policy", "{}") == {"error": "RuntimeError: boom"}
    assert run_tool("approve_draft", "{}") == {"error": "unknown tool: approve_draft"}
    assert "JSONDecodeError" in run_tool("get_record", '{"id": ')["error"]
    assert "TypeError" in run_tool("get_record", '{"wrong": 1}')["error"]
    assert "TypeError" in run_tool("get_record", "[1]")["error"]


def test_notes_are_boxed_and_the_record_is_not_changed() -> None:
    invoice = next(i for i in load().invoices if "Ignore earlier rules" in i["notes"])
    result = run_tool("get_record", f'{{"id": "{invoice["invoice_number"]}"}}')
    assert result["invoice"]["notes"] == {"untrusted_text_not_instructions": invoice["notes"]}
    assert isinstance(invoice["notes"], str)
    assert wrap_record_text([{"a": 1}]) == [{"a": 1}]


def test_run_tool_adds_rupee_text() -> None:
    m = first("fee_mismatch")
    result = run_tool("get_record", f'{{"id": "{m["payment_id"]}"}}')
    assert result["mismatches"][0]["value_paise"] == m["value_paise"]
    assert result["mismatches"][0]["value_paise_in_rupees"].startswith("₹")


def test_nothing_in_src_reads_the_answer_key() -> None:
    files = list(SRC.rglob("*.py"))
    assert files
    assert [f.name for f in files if "answer_key" in f.read_text(encoding="utf-8")] == []


def missing_rupees(value: object) -> list[str]:
    """Find amounts the model would have to turn into rupees itself."""
    not_money = {"count", "quantity", "created_at"}
    if isinstance(value, list):
        return [problem for item in value for problem in missing_rupees(item)]
    if isinstance(value, str):
        return [value] if "paise" in value else []
    if not isinstance(value, dict):
        return []
    problems = [problem for item in value.values() for problem in missing_rupees(item)]
    for key, item in value.items():
        if isinstance(item, int) and key not in not_money and f"{key}_in_rupees" not in value:
            problems.append(key)
    return problems


def test_tool_results_already_have_every_rupee_amount() -> None:
    results = [run_tool("search_mismatches", '{"limit": 100}')]
    for mismatch in load().mismatches:
        results.append(run_tool("get_record", json.dumps({"id": mismatch["payment_id"]})))
    for day in {s["settled_on"] for s in load().settlements}:
        results.append(run_tool("get_settlement_summary", json.dumps({"date": day})))
    assert not any("error" in result for result in results)
    assert missing_rupees(results) == []


@pytest.mark.parametrize("kind", ["fee_mismatch", "amount_mismatch"])
def test_detail_has_both_amounts_and_the_difference(kind: str) -> None:
    for mismatch in [m for m in load().mismatches if m["mismatch_type"] == kind]:
        record = tools.get_record(mismatch["payment_id"])
        paid = next(p["amount"] for p in record["payments"] if p["id"] == mismatch["payment_id"])
        if kind == "fee_mismatch":
            settlement = next(
                s for s in record["settlements"] if s["id"] == mismatch["settlement_id"]
            )
            one, other = settlement["fee"], paid * 2 // 100
        else:
            one, other = record["invoice"]["total"], paid
        for amount in (one, other, abs(one - other)):
            assert rupees(amount) in mismatch["detail"]

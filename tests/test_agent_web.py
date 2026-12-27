import json
import re
from copy import deepcopy

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from reconpilot.agent import tools
from reconpilot.agent.data import load
from reconpilot.agent.loop import AgentResult
from reconpilot.clients.base import ApiError
from reconpilot.matching import VALUE_RULES
from reconpilot.money import rupees
from reconpilot.web import app as web
from reconpilot.web.security import ASKS_PER_DAY, RateLimit

client = TestClient(web.app)
ADMIN = {"X-Admin-Token": "let-me-in"}


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    tools.DRAFTS.clear()
    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setenv("ADMIN_TOKEN", "let-me-in")


@pytest.fixture(autouse=True)
def fresh_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """A new app for every test, so one test's questions don't use up another's limit."""
    monkeypatch.setattr(f"{__name__}.client", TestClient(web.create_app()))


def test_ask_returns_the_agent_result(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "run_agent", lambda q: AgentResult(q, [], 0, "answered"))
    response = client.post("/ask", json={"question": "Hi"})
    assert response.status_code == 200
    assert response.json() == {
        "answer": "Hi",
        "steps": [],
        "tool_calls": 0,
        "stopped_reason": "answered",
        "verified_ids": [],
        "unverified_ids": [],
    }


def test_ask_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(question: str) -> AgentResult:
        raise ApiError("openrouter", "secret detail")

    monkeypatch.setattr(web, "run_agent", down)
    response = client.post("/ask", json={"question": "Hi"})
    assert response.status_code == 502
    assert "secret detail" not in response.text
    assert client.post("/ask", json={"question": ""}).status_code == 422
    assert client.post("/ask", json={"question": "x" * 301}).status_code == 422
    monkeypatch.delenv("LLM_API_KEY")
    assert client.post("/ask", json={"question": "Hi"}).status_code == 503


def test_approve_changes_only_the_status() -> None:
    draft = tools.draft_fix(load().mismatches[0]["mismatch_id"], "fix it", "because")
    records = deepcopy(load())
    assert client.get("/drafts").json() == [draft]

    response = client.post(f"/drafts/{draft['id']}/approve", headers=ADMIN)
    assert response.json() == {**draft, "status": "approved"}
    assert client.get("/drafts").json() == [{**draft, "status": "approved"}]
    assert load() == records
    assert client.post("/drafts/draft_unknown/approve", headers=ADMIN).status_code == 404


@pytest.mark.parametrize("token", [None, "", "wrong", "wröng".encode()])
def test_approve_needs_the_admin_token(token: str | bytes | None) -> None:
    draft = tools.draft_fix(load().mismatches[0]["mismatch_id"], "fix it", "because")
    headers = {} if token is None else {"X-Admin-Token": token}
    assert client.post(f"/drafts/{draft['id']}/approve", headers=headers).status_code == 401
    assert tools.DRAFTS[draft["id"]]["status"] == "pending"


def test_nobody_can_approve_when_the_server_has_no_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ADMIN_TOKEN")
    for headers in ({}, {"X-Admin-Token": ""}, ADMIN):
        assert client.post("/drafts/any/approve", headers=headers).status_code == 401


def test_each_visitor_gets_five_questions_an_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "run_agent", lambda q: AgentResult(q, [], 0, "answered"))

    def ask(ip: str, forwarded: str = "") -> int:
        headers = {"CF-Connecting-IP": ip, "X-Forwarded-For": forwarded}
        return client.post("/ask", json={"question": "Hi"}, headers=headers).status_code

    assert [ask("1.1.1.1") for _ in range(6)] == [200] * 5 + [429]
    assert ask("1.1.1.1", forwarded="9.9.9.9") == 429  # a fake header does not help
    assert ask("2.2.2.2") == 200


def test_all_visitors_together_have_a_daily_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "run_agent", lambda q: AgentResult(q, [], 0, "answered"))

    def ask(ip: str) -> int:
        headers = {"CF-Connecting-IP": ip}
        return client.post("/ask", json={"question": "Hi"}, headers=headers).status_code

    # One visitor's blocked questions must not count towards the total.
    assert [ask("blocked") for _ in range(20)].count(200) == 5
    others = [ask(f"visitor-{n}") for n in range(ASKS_PER_DAY - 5)]
    assert set(others) == {200}
    assert ask("one-more-visitor") == 429


def test_each_limit_has_its_own_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "run_agent", lambda q: AgentResult(q, [], 0, "answered"))

    def last_message(ips: list[str]) -> str:
        for ip in ips:
            reply = client.post("/ask", json={"question": "Hi"}, headers={"CF-Connecting-IP": ip})
        return reply.json()["detail"]

    assert last_message(["same"] * 6) == "You've asked 5 questions this hour; try later."
    everyone = [f"visitor-{n}" for n in range(ASKS_PER_DAY)]
    assert "daily question limit" in last_message(everyone)


def test_case_study_links_to_the_workspace_and_has_no_chat() -> None:
    page = client.get("/").text
    assert page.index('id="ways-h"') < page.index('id="one-h"') < page.index('id="built-h"')
    assert '<a class="go" href="/app">Go through them</a>' in page
    assert "ask-form" not in page


def page_payments(page: str) -> list[dict]:
    """The data the browser gets for all the payments."""
    return json.loads(page.split('type="application/json">')[1].split("</script>")[0])


def test_workspace_lists_every_exception_highest_value_first() -> None:
    response = client.get("/app")
    assert response.status_code == 200
    page = response.text
    mismatches = load().mismatches
    assert page.count('class="item"') == len(mismatches) == 37
    assert all(m["payment_id"] in page for m in mismatches)
    for kind in VALUE_RULES:
        found = [m["value_paise"] for m in mismatches if m["mismatch_type"] == kind]
        listed = page.split(f'<ul id="list-{kind}"')[1].split("</ul>")[0]
        values = [rupees(v) for v in sorted(found, reverse=True)]
        assert re.findall(r"<span>(₹.*?)</span>", listed) == values


def test_workspace_filter_has_each_type_with_its_total() -> None:
    page = client.get("/app").text
    for kind in VALUE_RULES:
        found = tools.search_mismatches(type=kind)
        assert re.search(f'data-kind="{kind}".*?<span>{found["count"]}</span></button>', page)
        rows = [p for p in page_payments(page) if p["kind"] == kind]
        assert sum(p["value_paise"] for p in rows) == found["total_value_paise"]


def test_workspace_asks_by_payment_when_there_is_no_invoice() -> None:
    page = client.get("/app").text
    ids = [p["ask_id"] for p in page_payments(page)]
    for m in load().mismatches:
        no_invoice = m["mismatch_type"] == "paid_no_invoice"
        assert m["payment_id" if no_invoice else "invoice_number"] in ids
    assert all("error" not in tools.get_record(id) for id in ids)


def test_workspace_has_the_agent_panel_and_a_hidden_token_field() -> None:
    page = client.get("/app").text
    assert 'id="ask-input" maxlength="300"' in page
    assert "I can't approve this myself." in page
    assert 'class="warn" hidden' in page
    assert 'id="token-form" hidden' in page
    assert '<input id="admin-token" type="password" autocomplete="off">' in page


def test_pages_never_insert_raw_html_or_store_the_token() -> None:
    script = client.get("/static/app.js")
    assert script.status_code == 200
    code = client.get("/").text + client.get("/app").text + script.text
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert unsafe not in code
    for storage in ("localStorage", "sessionStorage", "document.cookie", "console."):
        assert storage not in code


def test_limits_shows_the_questions_left_without_using_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "run_agent", lambda q: AgentResult(q, [], 0, "answered"))

    def limits(ip: str) -> dict:
        return client.get("/limits", headers={"CF-Connecting-IP": ip}).json()

    for left in (5, 4, 3, 2, 1, 0):
        assert limits("1.1.1.1") == {"per_hour": 5, "left": left, "daily_limit_reached": False}
        client.post("/ask", json={"question": "Hi"}, headers={"CF-Connecting-IP": "1.1.1.1"})
    assert limits("2.2.2.2")["left"] == 5
    for n in range(ASKS_PER_DAY - 5):
        client.post("/ask", json={"question": "Hi"}, headers={"CF-Connecting-IP": f"visitor-{n}"})
    assert limits("2.2.2.2")["daily_limit_reached"] is True


def test_a_used_up_model_quota_has_its_own_message(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_quota(question: str) -> AgentResult:
        raise ApiError("llm", "secret detail", 429)

    monkeypatch.setattr(web, "run_agent", no_quota)
    response = client.post("/ask", json={"question": "Hi"})
    assert response.status_code == 503
    assert "no free quota left" in response.json()["detail"]


def test_every_status_on_the_workspace_agrees_with_the_records() -> None:
    """The design assumed "Settled" and "Recorded". Here each one is looked up by the agent's tool."""
    for p in page_payments(client.get("/app").text):
        record = tools.get_record(p["payment_id"])
        settled = [s for s in record["settlements"] if s["payment_id"] == p["payment_id"]]
        books, paid, bank = p["evidence"]
        assert [r["who"] for r in p["evidence"]] == ["Books", "Payment", "Bank"]
        assert (bank["value"] == "None found") == (not settled) == (p["settlement_id"] == "")
        assert (bank["value"] == "Settled") <= bool(settled)
        if books["label"] == "Invoice":
            assert books["value"] == ("Recorded" if record["invoice"] else "None found")
        if p["kind"] == "duplicate_payment":
            assert (books["value"], paid["value"]) == ("One", "Two")
            assert len(record["payments"]) == 2
        if p["kind"] == "refund_not_in_books":
            assert (books["value"], record["book_refunds"]) == ("None found", [])
        # "short" and "more than" in the header are only true in this direction.
        if p["kind"] == "amount_mismatch":
            assert record["invoice"]["total"] > record["payments"][0]["amount"]
        if p["kind"] == "fee_mismatch":
            assert settled[0]["fee"] > settled[0]["amount"] * 2 // 100


def test_each_payment_has_its_own_address() -> None:
    invoices = [p["invoice"] for p in page_payments(client.get("/app").text)]
    assert len(set(invoices)) == len(invoices)


def test_the_limit_ends_after_an_hour() -> None:
    now = [0.0]
    limit = RateLimit(1, 3600, clock=lambda: now[0])
    limit.check("1.1.1.1")
    now[0] = 3599.0
    with pytest.raises(HTTPException) as error:
        limit.check("1.1.1.1")
    assert error.value.headers == {"Retry-After": "2"}
    now[0] = 3600.0
    limit.check("1.1.1.1")

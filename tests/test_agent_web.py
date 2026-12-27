from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from reconpilot.agent import tools
from reconpilot.agent.data import load
from reconpilot.agent.loop import AgentResult
from reconpilot.clients.base import ApiError
from reconpilot.web import app as web

client = TestClient(web.app)


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    tools.DRAFTS.clear()
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setenv("OPENROUTER_MODEL", "test/model")


def test_ask_returns_the_agent_result(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "run_agent", lambda q: AgentResult(q, [], 0, "answered"))
    response = client.post("/ask", json={"question": "Hi"})
    assert response.status_code == 200
    assert response.json() == {
        "answer": "Hi",
        "steps": [],
        "tool_calls": 0,
        "stopped_reason": "answered",
    }


def test_ask_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(question: str) -> AgentResult:
        raise ApiError("openrouter", "secret detail")

    monkeypatch.setattr(web, "run_agent", down)
    response = client.post("/ask", json={"question": "Hi"})
    assert response.status_code == 502
    assert "secret detail" not in response.text
    assert client.post("/ask", json={"question": ""}).status_code == 422
    assert client.post("/ask", json={"question": "x" * 501}).status_code == 422
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert client.post("/ask", json={"question": "Hi"}).status_code == 503


def test_approve_changes_only_the_status() -> None:
    draft = tools.draft_fix(load().mismatches[0]["mismatch_id"], "fix it", "because")
    records = deepcopy(load())
    assert client.get("/drafts").json() == [draft]

    response = client.post(f"/drafts/{draft['id']}/approve")
    assert response.json() == {**draft, "status": "approved"}
    assert client.get("/drafts").json() == [{**draft, "status": "approved"}]
    assert load() == records
    assert client.post("/drafts/draft_unknown/approve").status_code == 404

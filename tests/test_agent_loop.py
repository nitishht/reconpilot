import json
from typing import Any

import httpx
import pytest

from reconpilot.agent import guardrails, llm, loop
from reconpilot.agent.tools import TOOLS
from reconpilot.clients.base import ApiClient, ApiError

Row = dict[str, Any]


def tool_call(name: str, arguments: str, call_id: str = "call_1") -> Row:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


def asks_for(*calls: Row) -> Row:
    return {"role": "assistant", "content": None, "tool_calls": list(calls)}


def says(text: str | None) -> Row:
    return {"role": "assistant", "content": text}


class FakeModel:
    """Gives the prepared replies in order, and remembers the last conversation it saw."""

    def __init__(self, *replies: Row) -> None:
        self.replies = list(replies)
        self.seen: list[Row] = []

    def __call__(self, messages: list[Row]) -> Row:
        self.seen = list(messages)
        return self.replies.pop(0)

    def tool_results(self) -> list[Row]:
        return [json.loads(m["content"]) for m in self.seen if m["role"] == "tool"]


def use(monkeypatch: pytest.MonkeyPatch, *replies: Row) -> FakeModel:
    model = FakeModel(*replies)
    monkeypatch.setattr(loop, "call_model", model)
    return model


def test_direct_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    model = use(monkeypatch, says("Hello"))
    result = loop.run_agent("Hi")
    assert (result.answer, result.steps, result.stopped_reason) == ("Hello", [], "answered")
    assert [m["role"] for m in model.seen] == ["system", "user"]


def test_the_prompt_names_the_model_from_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODEL", "some/other-model")
    model = use(monkeypatch, says("Hello"))
    loop.run_agent("What model do you use?")
    prompt = model.seen[0]["content"]
    assert "you run on some/other-model" in prompt
    assert "{model}" not in prompt and "gemini" not in prompt.lower()


def test_one_tool_then_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    request = asks_for(tool_call("get_policy", '{"topic": "fee"}'))
    model = use(monkeypatch, request, says("The fee is 2%."))
    result = loop.run_agent("What is the fee?")
    assert result.answer == "The fee is 2%."
    assert result.tool_calls == 1
    step = result.steps[0]
    assert (step["step"], step["tool"], step["error"]) == (1, "get_policy", None)
    assert step["ms"] >= 0
    assert model.seen[2] is request  # sent back unchanged
    assert model.tool_results()[0]["topic"] == "fee"


def test_two_tools_in_one_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    fee = tool_call("get_policy", '{"topic": "fee"}', "call_a")
    refund = tool_call("get_policy", '{"topic": "refund"}', "call_b")
    model = use(monkeypatch, asks_for(fee, refund), says("Done"))
    result = loop.run_agent("Both rules?")
    assert [s["step"] for s in result.steps] == [1, 1]
    replies = [m for m in model.seen if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in replies] == ["call_a", "call_b"]
    assert [r["topic"] for r in model.tool_results()] == ["fee", "refund"]


def test_follow_up_call(monkeypatch: pytest.MonkeyPatch) -> None:
    first = asks_for(tool_call("search_mismatches", '{"limit": 1}'))
    second = asks_for(tool_call("get_policy", '{"topic": "fee"}'))
    use(monkeypatch, first, second, says("Done"))
    assert [s["step"] for s in loop.run_agent("Why?").steps] == [1, 2]


def test_step_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    again = asks_for(tool_call("get_policy", '{"topic": "fee"}'))
    model = use(monkeypatch, *[again] * 10)
    result = loop.run_agent("Loop forever")
    assert result.stopped_reason == "step_limit"
    assert len(model.replies) == 10 - loop.MAX_STEPS


def test_private_thinking_is_removed_from_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    use(monkeypatch, says("<thought>Let me\nthink.</thought>8 payments."))
    assert loop.run_agent("Hi").answer == "8 payments."


@pytest.mark.parametrize("content", [None, "", "<thought>only thinking</thought>", "<thought>cut"])
def test_empty_answer_is_not_shown_as_an_answer(
    monkeypatch: pytest.MonkeyPatch, content: str | None
) -> None:
    use(monkeypatch, says(content))
    result = loop.run_agent("Hi")
    assert (result.answer, result.stopped_reason) == ("I don't know.", "empty_answer")


@pytest.mark.parametrize(
    ("name", "arguments", "error"),
    [
        ("approve_draft", "{}", "unknown tool"),
        ("get_record", '{"id": ', "JSONDecodeError"),
        ("get_policy", '{"topic": "fee"}', "boom"),
    ],
)
def test_the_loop_carries_on_after_a_tool_problem(
    monkeypatch: pytest.MonkeyPatch, name: str, arguments: str, error: str
) -> None:
    def broken(topic: str) -> Row:
        raise RuntimeError("boom")

    monkeypatch.setitem(guardrails.TOOL_FUNCS, "get_policy", broken)
    model = use(monkeypatch, asks_for(tool_call(name, arguments)), says("Sorry"))
    result = loop.run_agent("Try")
    assert result.answer == "Sorry"
    assert error in result.steps[0]["error"]
    assert error in model.tool_results()[0]["error"]


# --- llm.py, against a fake provider


def fake_provider(monkeypatch: pytest.MonkeyPatch, *replies: httpx.Response) -> list[Row]:
    sent: list[Row] = []
    queue = list(replies)

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return queue.pop(0)

    http = httpx.Client(base_url=llm.DEFAULT_BASE_URL, transport=httpx.MockTransport(answer))
    api = ApiClient("llm", http=http, sleep=lambda seconds: None)
    monkeypatch.setattr(llm, "client", lambda: api)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    return sent


def test_call_model_retries_a_429_and_sends_the_right_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = httpx.Response(200, json={"choices": [{"message": says("Hi")}]})
    sent = fake_provider(monkeypatch, httpx.Response(429), good)
    assert llm.call_model([{"role": "user", "content": "Hi"}]) == says("Hi")
    assert len(sent) == 2
    assert sent[0]["model"] == "gemini-3.5-flash-lite"
    assert sent[0]["temperature"] == 0
    assert sent[0]["tools"] == TOOLS
    assert "provider" not in sent[0]


def test_openrouter_still_works_and_gets_its_routing_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = httpx.Response(200, json={"choices": [{"message": says("Hi")}]})
    sent = fake_provider(monkeypatch, good)
    monkeypatch.setenv("LLM_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("LLM_MODEL", "test/model")
    llm.call_model([])
    assert sent[0]["model"] == "test/model"
    assert sent[0]["provider"] == {"only": ["google-ai-studio"]}


def test_a_missing_key_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    llm.client.cache_clear()
    with pytest.raises(ApiError, match="LLM_API_KEY"):
        llm.client()


@pytest.mark.parametrize(
    "body",
    [
        {"error": {"code": 502, "message": "down"}},
        {"choices": []},
        {"choices": [{"error": {"code": 502}, "message": says("Hal")}]},
    ],
)
def test_an_error_inside_a_200_is_an_error(monkeypatch: pytest.MonkeyPatch, body: Row) -> None:
    fake_provider(monkeypatch, httpx.Response(200, json=body))
    with pytest.raises(ApiError):
        llm.call_model([])

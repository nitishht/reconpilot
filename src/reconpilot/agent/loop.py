"""The agent loop: ask the model, run the tools it asks for, repeat until it answers."""

import json
import time
from dataclasses import dataclass, field
from typing import Any

from reconpilot.agent.answers import check_ids, clean_answer, remove_thoughts
from reconpilot.agent.guardrails import run_tool
from reconpilot.agent.llm import call_model, model_name
from reconpilot.agent.prompts import system_prompt

Row = dict[str, Any]
MAX_STEPS = 6  # one step is one call to the model


@dataclass
class AgentResult:
    answer: str = ""
    steps: list[Row] = field(default_factory=list)  # one entry per tool call
    tool_calls: int = 0
    stopped_reason: str = ""  # "answered", "empty_answer" or "step_limit"
    verified_ids: list[str] = field(default_factory=list)  # IDs in the answer that are real
    unverified_ids: list[str] = field(default_factory=list)  # IDs that are in no record


def run_agent(question: str) -> AgentResult:
    result = AgentResult()
    messages: list[Row] = [
        {"role": "system", "content": system_prompt(model_name())},
        {"role": "user", "content": question},
    ]
    for step in range(1, MAX_STEPS + 1):
        message = call_model(messages)
        calls = message.get("tool_calls")
        if not calls:  # no tool wanted, so this is the answer
            answer = remove_thoughts(message.get("content") or "")
            result.verified_ids, result.unverified_ids = check_ids(answer)
            result.answer = clean_answer(answer) or "I don't know."
            result.stopped_reason = "answered" if answer else "empty_answer"
            return result

        messages.append(message)  # unchanged: the model needs to see its own request
        for call in calls:
            name, arguments = call["function"]["name"], call["function"]["arguments"]
            started = time.perf_counter()
            output = run_tool(name, arguments)
            ms = round((time.perf_counter() - started) * 1000, 1)
            result.tool_calls += 1
            result.steps.append(
                {
                    "step": step,
                    "tool": name,
                    "args": arguments,
                    "ms": ms,
                    "error": output.get("error"),
                }
            )
            # Every call needs its own reply, matched by id.
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(output, ensure_ascii=False),
                }
            )

    result.answer = "I stopped before finding an answer. Please ask a smaller question."
    result.stopped_reason = "step_limit"
    return result

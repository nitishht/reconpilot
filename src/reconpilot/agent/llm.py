"""One call to the model, sent through our own API client.

Any provider with an OpenAI-style API works. The default is Google's Gemini API.
"""

import os
from functools import cache
from typing import Any
from uuid import uuid4

import httpx

from reconpilot.agent.pacing import Pacer
from reconpilot.agent.tools import TOOLS
from reconpilot.clients.auth import ApiKeyAuth
from reconpilot.clients.base import ApiClient, ApiError

Row = dict[str, Any]
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
LLM_TIMEOUT_SECONDS = 60.0  # a model is much slower than a normal API


def base_url() -> str:
    return os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL


def model_name() -> str:
    return os.environ.get("LLM_MODEL") or DEFAULT_MODEL


def is_configured() -> bool:
    return bool(os.environ.get("LLM_API_KEY"))


@cache
def pacer() -> Pacer:
    return Pacer(model_name())


@cache  # one client, so all calls share one connection and one pacer
def client() -> ApiClient:
    if not is_configured():
        raise ApiError("llm", "LLM_API_KEY is not set")
    http = httpx.Client(
        base_url=base_url(),
        timeout=LLM_TIMEOUT_SECONDS,
        event_hooks={"request": [pacer()]},
    )
    return ApiClient("llm", auth=ApiKeyAuth(os.environ["LLM_API_KEY"]), http=http)


def call_model(messages: list[Row]) -> Row:
    """Send the whole conversation. Return the model's next message."""
    body = {
        "model": model_name(),
        "messages": messages,
        "tools": TOOLS,
        "temperature": 0,
    }
    if "openrouter.ai" in base_url():  # only OpenRouter knows this field
        body["provider"] = {"only": ["google-ai-studio"]}
    if "googleapis.com" in base_url():  # "minimal" is the least thinking
        body["extra_body"] = {"google": {"thinking_config": {"thinking_level": "minimal"}}}
    # The client retries a POST only with a key. Asking a model twice changes no data,
    # so a retry is safe here even if the provider ignores the key.
    reply = client().post("/chat/completions", json=body, idempotency_key=uuid4().hex).json()
    # OpenRouter can answer 200 and still put an error in the body.
    if "error" in reply or not reply.get("choices"):
        raise ApiError("llm", f"no answer: {reply.get('error')}")
    choice = reply["choices"][0]
    if "error" in choice:
        raise ApiError("llm", f"answer broke off: {choice['error']}")
    return choice["message"]

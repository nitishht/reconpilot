"""One call to the model on OpenRouter, sent through our own API client."""

import os
from functools import cache
from typing import Any
from uuid import uuid4

import httpx

from reconpilot.agent.tools import TOOLS
from reconpilot.clients.auth import ApiKeyAuth
from reconpilot.clients.base import ApiClient, ApiError

Row = dict[str, Any]
BASE_URL = "https://openrouter.ai/api/v1"
LLM_TIMEOUT_SECONDS = 60.0  # a model is much slower than a normal API


@cache  # one client, so its connection is reused
def client() -> ApiClient:
    return ApiClient(
        "openrouter",
        auth=ApiKeyAuth(os.environ["OPENROUTER_API_KEY"]),
        http=httpx.Client(base_url=BASE_URL, timeout=LLM_TIMEOUT_SECONDS),
    )


def call_model(messages: list[Row]) -> Row:
    """Send the whole conversation. Return the model's next message."""
    body = {
        "model": os.environ["OPENROUTER_MODEL"],
        "messages": messages,
        "tools": TOOLS,
        "temperature": 0,
        "provider": {"only": ["google-ai-studio"]},
    }
    # The client retries a POST only with a key. Asking a model twice changes no data,
    # so a retry is safe here even if OpenRouter ignores the key.
    reply = client().post("/chat/completions", json=body, idempotency_key=uuid4().hex).json()
    # OpenRouter can answer 200 and still put an error in the body.
    if "error" in reply or not reply.get("choices"):
        raise ApiError("openrouter", f"no answer: {reply.get('error')}")
    choice = reply["choices"][0]
    if "error" in choice:
        raise ApiError("openrouter", f"answer broke off: {choice['error']}")
    return choice["message"]

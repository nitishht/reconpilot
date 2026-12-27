"""Keep model calls under the provider's per-minute limits."""

import time
from collections.abc import Callable
from threading import Lock

import httpx

# Model -> (requests per minute, tokens per minute).
LIMITS = {
    "gemma-4-31b-it": (30, 16_000),
    "gemini-3.5-flash-lite": (15, 250_000),
}
SAFE_LIMITS = (15, 16_000)  # for a model that is not in the list
WINDOW_SECONDS = 60.0
CHARS_PER_TOKEN = 3  # a careful guess: IDs and JSON use more tokens than plain English


class Pacer:
    """httpx calls this before every request, so our client's retries are counted too."""

    def __init__(
        self,
        model: str,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_requests, self.max_tokens = LIMITS.get(model, SAFE_LIMITS)
        self.sleep = sleep
        self.clock = clock
        self.waited = 0.0  # total seconds spent waiting; the evaluation leaves this out
        self.lock = Lock()  # the web app can ask several questions at once
        self.sent: list[tuple[float, int]] = []  # (time, tokens) for the last minute

    def __call__(self, request: httpx.Request) -> None:
        tokens = len(request.content) // CHARS_PER_TOKEN
        with self.lock:
            while self.is_full(tokens):
                oldest = self.sent[0][0]
                wait = max(oldest + WINDOW_SECONDS - self.clock(), 0.01)
                self.sleep(wait)
                self.waited += wait
            self.sent.append((self.clock(), tokens))

    def is_full(self, tokens: int) -> bool:
        cutoff = self.clock() - WINDOW_SECONDS
        self.sent = [(at, used) for at, used in self.sent if at > cutoff]
        if not self.sent:
            return False  # nothing to wait for, even if this one request is very big
        used = sum(used for _, used in self.sent)
        too_many = len(self.sent) >= self.max_requests
        return too_many or used + tokens > self.max_tokens

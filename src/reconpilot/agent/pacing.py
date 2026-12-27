"""Keep model calls under the provider's per-minute limits."""

import time
from collections.abc import Callable
from threading import Lock

import httpx

MAX_REQUESTS_PER_MINUTE = 30
MAX_TOKENS_PER_MINUTE = 16_000
WINDOW_SECONDS = 60.0
CHARS_PER_TOKEN = 3  # a careful guess: IDs and JSON use more tokens than plain English


class Pacer:
    """httpx calls this before every request, so our client's retries are counted too."""

    def __init__(
        self,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.sleep = sleep
        self.clock = clock
        self.lock = Lock()  # the web app can ask several questions at once
        self.sent: list[tuple[float, int]] = []  # (time, tokens) for the last minute

    def __call__(self, request: httpx.Request) -> None:
        tokens = len(request.content) // CHARS_PER_TOKEN
        with self.lock:
            while self.is_full(tokens):
                oldest = self.sent[0][0]
                self.sleep(max(oldest + WINDOW_SECONDS - self.clock(), 0.01))
            self.sent.append((self.clock(), tokens))

    def is_full(self, tokens: int) -> bool:
        cutoff = self.clock() - WINDOW_SECONDS
        self.sent = [(at, used) for at, used in self.sent if at > cutoff]
        if not self.sent:
            return False  # nothing to wait for, even if this one request is very big
        used = sum(used for _, used in self.sent)
        too_many = len(self.sent) >= MAX_REQUESTS_PER_MINUTE
        return too_many or used + tokens > MAX_TOKENS_PER_MINUTE

"""Who may approve a draft, and how many questions may be asked."""

import os
import secrets
import time
from collections.abc import Callable
from threading import Lock

from fastapi import HTTPException, Request

ASKS_PER_HOUR = 5  # for one visitor
ASKS_PER_DAY = 100  # for all visitors together, to protect the model quota
HOUR = 3600
DAY = 24 * HOUR


def check_admin(token: str | None) -> None:
    expected = os.environ.get("ADMIN_TOKEN")
    # If the server has no ADMIN_TOKEN, nobody can approve anything.
    # compare_digest takes the same time for any wrong token, so it gives no hints.
    if not expected or not secrets.compare_digest((token or "").encode(), expected.encode()):
        raise HTTPException(401, "Admin token missing or wrong.")


def visitor_ip(request: Request) -> str:
    """Render sits behind Cloudflare, which sets this header itself.

    X-Forwarded-For is not used, because a visitor can send a fake one.
    """
    direct = request.client.host if request.client else "unknown"
    return request.headers.get("CF-Connecting-IP") or direct


class RateLimit:
    """At most `limit` questions per `seconds` for each key, such as a visitor's IP.

    Counts in memory, so a restart starts from zero.
    """

    def __init__(
        self,
        limit: int,
        seconds: int,
        message: str = "Too many questions. Try again later.",
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.seconds = seconds
        self.message = message
        self.clock = clock
        self.lock = Lock()
        self.asked: dict[str, list[float]] = {}  # key -> times of recent questions

    def left(self, key: str) -> int:
        """How many questions this key can still ask. Looking does not use one up."""
        start = self.clock() - self.seconds
        with self.lock:
            return max(0, self.limit - sum(t > start for t in self.asked.get(key, [])))

    def check(self, key: str) -> None:
        now = self.clock()
        with self.lock:
            # Forget the old questions of every key, so the dict cannot grow forever.
            recent = {k: [t for t in v if t > now - self.seconds] for k, v in self.asked.items()}
            self.asked = {k: v for k, v in recent.items() if v}
            times = self.asked.setdefault(key, [])
            if len(times) >= self.limit:
                wait = int(times[0] + self.seconds - now) + 1
                raise HTTPException(429, self.message, {"Retry-After": str(wait)})
            times.append(now)

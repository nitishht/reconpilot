"""Who may approve a draft, and how often one visitor may ask a question."""

import os
import secrets
import time
from collections.abc import Callable
from threading import Lock

from fastapi import HTTPException, Request

ASKS_PER_HOUR = 5
HOUR_SECONDS = 3600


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


class HourlyLimit:
    """Counts in memory, so a restart starts from zero."""

    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.clock = clock
        self.lock = Lock()
        self.asked: dict[str, list[float]] = {}  # ip -> times of recent questions

    def check(self, ip: str) -> None:
        now = self.clock()
        with self.lock:
            # Forget old questions of every visitor, so the dict cannot grow forever.
            recent = {k: [t for t in v if t > now - HOUR_SECONDS] for k, v in self.asked.items()}
            self.asked = {k: v for k, v in recent.items() if v}
            times = self.asked.setdefault(ip, [])
            if len(times) >= self.limit:
                wait = int(times[0] + HOUR_SECONDS - now) + 1
                raise HTTPException(
                    429, "Too many questions. Try again later.", {"Retry-After": str(wait)}
                )
            times.append(now)

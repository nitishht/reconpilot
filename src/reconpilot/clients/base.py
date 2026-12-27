"""One HTTP client for every API: retries, backoff, Retry-After, timeouts and token refresh."""

import logging
import random
import re
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

log = logging.getLogger("reconpilot.clients")

MAX_TRIES = 5
TIMEOUT_SECONDS = 3.0
MAX_RETRY_AFTER_SECONDS = 60
RETRY_STATUSES = {429, 500, 502, 503, 504}
# The parts of a Google 429 body that name the limit: which one, how big, how long to wait.
QUOTA_FIELDS = re.compile(
    r'"(?:quotaMetric|quotaId|quotaValue|retryDelay)":\s*"[^"]*"'
    r'|Quota exceeded for metric: [^"\\]*'
    r"|Please retry in [\d.]+\w*"
)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}  # reading twice does no harm


class Auth(Protocol):
    """Anything that can sign a request. See auth.py."""

    def headers(self) -> dict[str, str]: ...

    def refresh(self) -> bool:
        """Get a new token. Return False if this kind of auth cannot refresh."""
        ...


class NoAuth:
    def headers(self) -> dict[str, str]:
        return {}

    def refresh(self) -> bool:
        return False


class ApiError(Exception):
    """The call failed and we stopped trying."""

    def __init__(self, source: str, message: str, status: int | None = None) -> None:
        super().__init__(f"{source}: {message}")
        self.source = source
        self.status = status


def backoff_seconds(attempt: int) -> int:
    """Return how many seconds to wait after a failed attempt."""
    wait = 2 ** (attempt - 1)
    return min(wait, 30)


def should_retry(status_code: int) -> bool:
    """Return True if waiting and trying again could help."""
    return status_code in RETRY_STATUSES


def parse_retry_after(value: str | None) -> float | None:
    """Read a Retry-After header given in seconds. Other forms are ignored."""
    if value is None or not value.strip().isdigit():
        return None
    return min(float(value), MAX_RETRY_AFTER_SECONDS)


class ApiClient:
    def __init__(
        self,
        source: str,
        base_url: str = "",
        auth: Auth | None = None,
        *,
        http: httpx.Client | None = None,
        max_tries: int = MAX_TRIES,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float, float], float] = random.uniform,
        idempotency_header: str = "Idempotency-Key",
    ) -> None:
        self.source = source
        self.auth = auth or NoAuth()
        self.http = http or httpx.Client(base_url=base_url, timeout=TIMEOUT_SECONDS)
        self.max_tries = max_tries
        self.sleep = sleep  # tests pass a fake, so they never really wait
        self.jitter = jitter
        self.idempotency_header = idempotency_header

    def wait_seconds(self, attempt: int, response: httpx.Response | None) -> float:
        """The server's Retry-After wins. Otherwise full jitter: 0 up to the backoff."""
        if response is not None:
            retry_after = parse_retry_after(response.headers.get("Retry-After"))
            if retry_after is not None:
                return retry_after
        return self.jitter(0, backoff_seconds(attempt))

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        idempotency_key: str | None = None,
    ) -> httpx.Response:
        method = method.upper()
        extra_headers: dict[str, str] = {}
        if idempotency_key:
            extra_headers[self.idempotency_header] = idempotency_key
        # A write is only safe to repeat if the server can spot the repeat.
        can_retry = method in SAFE_METHODS or idempotency_key is not None
        refreshed = False

        for attempt in range(1, self.max_tries + 1):
            # response is None when no answer came back (timeout or network error)
            response, status = self._send(method, path, params, json, extra_headers)
            if response is not None and response.status_code == 429:
                self._log_rate_limit(response, attempt)

            # 401 means the server refused before doing anything, so one retry is safe.
            if status == "401" and not refreshed and self.auth.refresh():
                refreshed = True
                self._log(status, attempt, "refresh")
                continue
            if response is not None and not should_retry(response.status_code):
                self._log(status, attempt, "done")
                return self._finish(response)
            if not can_retry or attempt == self.max_tries:
                self._log(status, attempt, "gave_up")
                raise ApiError(
                    self.source,
                    f"{method} {path} failed: {status} after {attempt} tries",
                    response.status_code if response is not None else None,
                )

            wait = self.wait_seconds(attempt, response)
            self._log(status, attempt, "retry", wait)
            self.sleep(wait)

        # Only reached when the last try was used up by a token refresh.
        raise ApiError(self.source, f"{method} {path} failed: no tries left after refresh", 401)

    def _send(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None,
        json: Any,
        extra_headers: dict[str, str],
    ) -> tuple[httpx.Response | None, str]:
        """Return (response, status for the log). No answer gives (None, reason)."""
        headers = {**self.auth.headers(), **extra_headers}
        try:
            response = self.http.request(method, path, params=params, json=json, headers=headers)
        except httpx.TimeoutException:
            return None, "timeout"
        except httpx.TransportError:
            # Refused, reset or dropped connection. Like a timeout, we got no answer.
            # This must come after TimeoutException, which is a kind of TransportError.
            return None, "network_error"
        return response, str(response.status_code)

    def _finish(self, response: httpx.Response) -> httpx.Response:
        """Return a success. Turn 400, 403, 404 and other final errors into ApiError."""
        if response.is_success:
            return response
        message = f"{response.request.method} {response.request.url.path} failed: "
        message += f"{response.status_code} {response.text[:200]}"
        raise ApiError(self.source, message, response.status_code)

    def _log_rate_limit(self, response: httpx.Response, attempt: int) -> None:
        # These tell us which limit we hit (per minute, per day...). The quota fields come late
        # in a long body, so we pick them out instead of hoping they are in the first part.
        log.warning(
            "source=%s status=429 attempt=%d retry_after=%s quota=%s body=%s",
            self.source,
            attempt,
            response.headers.get("Retry-After"),
            QUOTA_FIELDS.findall(response.text),
            response.text[:300],
        )

    def _log(self, status: str, attempt: int, action: str, wait: float = 0.0) -> None:
        log.info(
            "source=%s status=%s attempt=%d action=%s wait=%.2f",
            self.source,
            status,
            attempt,
            action,
            wait,
        )

    def get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        return self.request("GET", path, params=params)

    def post(
        self, path: str, json: Any = None, idempotency_key: str | None = None
    ) -> httpx.Response:
        return self.request("POST", path, json=json, idempotency_key=idempotency_key)

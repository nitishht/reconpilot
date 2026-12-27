from collections.abc import Callable

import httpx
import pytest

from reconpilot.clients.base import ApiClient, ApiError, parse_retry_after

Handler = Callable[[httpx.Request], httpx.Response]


class Script:
    """A fake server: answers each request with the next reply in the list."""

    def __init__(self, replies: list[httpx.Response | Exception]) -> None:
        self.replies = replies
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeAuth:
    def __init__(self, can_refresh: bool = True) -> None:
        self.token = "old"
        self.can_refresh = can_refresh
        self.refreshes = 0

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def refresh(self) -> bool:
        if not self.can_refresh:
            return False
        self.refreshes += 1
        self.token = f"new{self.refreshes}"
        return True


def make_client(script: Script, auth: FakeAuth | None = None) -> tuple[ApiClient, list[float]]:
    waits: list[float] = []
    http = httpx.Client(base_url="https://api.test", transport=httpx.MockTransport(script))
    client = ApiClient(
        "test", auth=auth, http=http, sleep=waits.append, jitter=lambda low, high: high
    )
    return client, waits


def ok() -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


def timeout() -> httpx.ReadTimeout:
    return httpx.ReadTimeout("too slow")


def test_success_needs_one_call() -> None:
    script = Script([ok()])
    client, waits = make_client(script)
    assert client.get("/x").json() == {"ok": True}
    assert len(script.requests) == 1
    assert waits == []


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_retries_server_errors_then_succeeds(status: int) -> None:
    script = Script([httpx.Response(status), httpx.Response(status), ok()])
    client, waits = make_client(script)
    assert client.get("/x").status_code == 200
    assert waits == [1, 2]  # jitter is fixed to the top of the range in these tests


def test_retries_timeouts() -> None:
    script = Script([timeout(), ok()])
    client, waits = make_client(script)
    assert client.get("/x").status_code == 200
    assert waits == [1]


def test_gives_up_after_5_tries() -> None:
    script = Script([httpx.Response(500)] * 5)
    client, waits = make_client(script)
    with pytest.raises(ApiError, match="after 5 tries"):
        client.get("/x")
    assert len(script.requests) == 5
    assert waits == [1, 2, 4, 8]


@pytest.mark.parametrize("status", [400, 403, 404])
def test_never_retries_client_errors(status: int) -> None:
    script = Script([httpx.Response(status, text="nope")])
    client, waits = make_client(script)
    with pytest.raises(ApiError) as error:
        client.get("/x")
    assert error.value.status == status
    assert len(script.requests) == 1
    assert waits == []


def test_obeys_retry_after() -> None:
    script = Script([httpx.Response(429, headers={"Retry-After": "7"}), ok()])
    client, waits = make_client(script)
    client.get("/x")
    assert waits == [7]


def test_retry_after_is_capped_and_odd_values_ignored() -> None:
    assert parse_retry_after("3") == 3
    assert parse_retry_after("9999") == 60
    assert parse_retry_after("Wed, 21 Oct 2026 07:28:00 GMT") is None
    assert parse_retry_after(None) is None


def test_jitter_is_between_zero_and_backoff() -> None:
    seen: list[tuple[float, float]] = []

    def jitter(low: float, high: float) -> float:
        seen.append((low, high))
        return 0.5

    script = Script([httpx.Response(503), httpx.Response(503), ok()])
    http = httpx.Client(base_url="https://api.test", transport=httpx.MockTransport(script))
    waits: list[float] = []
    ApiClient("test", http=http, sleep=waits.append, jitter=jitter).get("/x")
    assert seen == [(0, 1), (0, 2)]
    assert waits == [0.5, 0.5]


def test_401_refreshes_once_and_retries_with_new_token() -> None:
    script = Script([httpx.Response(401), ok()])
    auth = FakeAuth()
    client, waits = make_client(script, auth)
    assert client.get("/x").status_code == 200
    assert auth.refreshes == 1
    assert [r.headers["Authorization"] for r in script.requests] == ["Bearer old", "Bearer new1"]
    assert waits == []


def test_second_401_fails_clearly() -> None:
    script = Script([httpx.Response(401), httpx.Response(401)])
    auth = FakeAuth()
    client, _ = make_client(script, auth)
    with pytest.raises(ApiError) as error:
        client.get("/x")
    assert error.value.status == 401
    assert auth.refreshes == 1
    assert len(script.requests) == 2


def test_401_without_refresh_fails_at_once() -> None:
    script = Script([httpx.Response(401)])
    client, _ = make_client(script, FakeAuth(can_refresh=False))
    with pytest.raises(ApiError):
        client.get("/x")
    assert len(script.requests) == 1


def test_post_without_idempotency_key_is_not_retried() -> None:
    for reply in (httpx.Response(500), timeout()):
        script = Script([reply])
        client, waits = make_client(script)
        with pytest.raises(ApiError):
            client.post("/orders", json={"amount": 100})
        assert len(script.requests) == 1
        assert waits == []


def test_post_with_idempotency_key_is_retried_with_same_key() -> None:
    script = Script([httpx.Response(503), timeout(), ok()])
    client, _ = make_client(script)
    client.post("/orders", json={"amount": 100}, idempotency_key="order-1")
    assert [r.headers["Idempotency-Key"] for r in script.requests] == ["order-1"] * 3


def test_post_401_is_retried_once_even_without_key() -> None:
    script = Script([httpx.Response(401), ok()])
    client, _ = make_client(script, FakeAuth())
    assert client.post("/orders", json={}).status_code == 200


def test_default_timeout_is_3_seconds() -> None:
    client = ApiClient("test", "https://api.test")
    assert client.http.timeout == httpx.Timeout(3.0)


def test_logs_source_status_attempt_and_wait(caplog: pytest.LogCaptureFixture) -> None:
    script = Script([httpx.Response(500), ok()])
    client, _ = make_client(script)
    with caplog.at_level("INFO", logger="reconpilot.clients"):
        client.get("/x")
    assert "source=test status=500 attempt=1 action=retry wait=1.00" in caplog.text
    assert "source=test status=200 attempt=2 action=done" in caplog.text


def network_error() -> httpx.ConnectError:
    return httpx.ConnectError("connection refused")


def test_retries_network_errors_on_reads() -> None:
    script = Script([network_error(), httpx.RemoteProtocolError("dropped"), ok()])
    client, waits = make_client(script)
    assert client.get("/x").status_code == 200
    assert waits == [1, 2]


def test_gives_up_after_5_network_errors() -> None:
    script = Script([network_error() for _ in range(5)])
    client, _ = make_client(script)
    with pytest.raises(ApiError, match="network_error after 5 tries"):
        client.get("/x")
    assert len(script.requests) == 5


def test_post_without_key_is_not_retried_on_network_error() -> None:
    script = Script([network_error()])
    client, waits = make_client(script)
    with pytest.raises(ApiError):
        client.post("/orders", json={"amount": 100})
    assert len(script.requests) == 1
    assert waits == []


def test_post_with_key_is_retried_on_network_error() -> None:
    script = Script([network_error(), ok()])
    client, _ = make_client(script)
    assert client.post("/orders", json={}, idempotency_key="order-2").status_code == 200
    assert len(script.requests) == 2


def test_logs_network_errors(caplog: pytest.LogCaptureFixture) -> None:
    script = Script([network_error(), ok()])
    client, _ = make_client(script)
    with caplog.at_level("INFO", logger="reconpilot.clients"):
        client.get("/x")
    assert "status=network_error attempt=1 action=retry" in caplog.text


def test_429_logs_retry_after_and_body(caplog: pytest.LogCaptureFixture) -> None:
    limited = httpx.Response(429, headers={"Retry-After": "7"}, json={"code": 44})
    client, _ = make_client(Script([limited, ok()]))
    with caplog.at_level("WARNING", logger="reconpilot.clients"):
        client.get("/x")
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert warnings == ['source=test status=429 attempt=1 retry_after=7 quota=[] body={"code":44}']


def test_giving_up_keeps_the_last_status() -> None:
    client, _ = make_client(Script([httpx.Response(429)] * 5))
    with pytest.raises(ApiError) as error:
        client.get("/x")
    assert error.value.status == 429


def test_429_logs_which_quota_was_hit(caplog: pytest.LogCaptureFixture) -> None:
    metric = "generativelanguage.googleapis.com/generate_content_free_tier_requests"
    message = "See the docs. " * 40  # Google puts the useful part after a long text
    message += (
        f"\n* Quota exceeded for metric: {metric}, limit: 20, model: m\nPlease retry in 34.5s."
    )
    violation = {"quotaMetric": metric, "quotaId": "RequestsPerDay-FreeTier", "quotaValue": "20"}
    details = [{"violations": [violation]}, {"retryDelay": "34s"}]
    body = [{"error": {"code": 429, "message": message, "details": details}}]
    client, _ = make_client(Script([httpx.Response(429, json=body), ok()]))
    with caplog.at_level("WARNING", logger="reconpilot.clients"):
        client.get("/x")
    for part in ("RequestsPerDay-FreeTier", '"quotaValue":"20"', "limit: 20", "34.5s", '"34s"'):
        assert part in caplog.text

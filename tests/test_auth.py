import base64

import httpx
import pytest
from fastapi.testclient import TestClient

from chaosbank.app import Settings, create_app
from reconpilot.clients.auth import (
    ZOHO_TOKEN_URL,
    BasicAuth,
    ChaosBankAuth,
    ZohoAuth,
    exchange_zoho_grant_code,
)
from reconpilot.clients.base import ApiClient, ApiError


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def zoho_http(replies: list[httpx.Response], seen: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return replies.pop(0)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_basic_auth_header() -> None:
    auth = BasicAuth("rzp_test_id", "shh")
    expected = "Basic " + base64.b64encode(b"rzp_test_id:shh").decode()
    assert auth.headers() == {"Authorization": expected}
    assert auth.refresh() is False


def test_zoho_refresh_uses_india_domain_and_header() -> None:
    seen: list[httpx.Request] = []
    http = zoho_http([httpx.Response(200, json={"access_token": "a1", "expires_in": 3600})], seen)
    auth = ZohoAuth("cid", "csecret", "rtoken", http=http)
    assert auth.headers() == {"Authorization": "Zoho-oauthtoken a1"}
    request = seen[0]
    assert str(request.url).startswith(ZOHO_TOKEN_URL)
    assert request.url.host == "accounts.zoho.in"
    assert request.method == "POST"
    assert request.url.params["grant_type"] == "refresh_token"
    assert request.url.params["refresh_token"] == "rtoken"


def test_zoho_token_is_reused_until_nearly_expired() -> None:
    seen: list[httpx.Request] = []
    replies = [
        httpx.Response(200, json={"access_token": "a1", "expires_in": 3600}),
        httpx.Response(200, json={"access_token": "a2", "expires_in": 3600}),
    ]
    clock = FakeClock()
    auth = ZohoAuth("cid", "csecret", "rtoken", http=zoho_http(replies, seen), clock=clock)
    auth.headers()
    clock.now = 3500
    assert auth.headers()["Authorization"].endswith("a1")
    assert len(seen) == 1
    clock.now = 3575  # less than 30 seconds left
    assert auth.headers()["Authorization"].endswith("a2")
    assert len(seen) == 2


def test_zoho_error_inside_200_is_an_error() -> None:
    http = zoho_http([httpx.Response(200, json={"error": "invalid_code"})], [])
    auth = ZohoAuth("cid", "csecret", "bad", http=http)
    with pytest.raises(ApiError, match="invalid_code"):
        auth.headers()


def test_exchange_grant_code_returns_refresh_token() -> None:
    seen: list[httpx.Request] = []
    reply = {"access_token": "a1", "refresh_token": "r1", "expires_in": 3600}
    data = exchange_zoho_grant_code(
        "code1", "cid", "cs", zoho_http([httpx.Response(200, json=reply)], seen)
    )
    assert data["refresh_token"] == "r1"
    assert seen[0].url.params["grant_type"] == "authorization_code"
    assert seen[0].url.params["code"] == "code1"


def test_exchange_without_refresh_token_fails() -> None:
    reply = {"access_token": "a1", "expires_in": 3600}
    with pytest.raises(ApiError, match="no refresh token"):
        exchange_zoho_grant_code(
            "used", "cid", "cs", zoho_http([httpx.Response(200, json=reply)], [])
        )


def test_error_message_never_contains_the_reply_body() -> None:
    http = zoho_http([httpx.Response(500, text="secret-looking-text")], [])
    with pytest.raises(ApiError) as error:
        ZohoAuth("cid", "csecret", "rtoken", http=http).headers()
    assert "secret-looking-text" not in str(error.value)


def test_chaosbank_auth_against_real_app_recovers_from_401_fault() -> None:
    settings = Settings(client_secret="s3cret", admin_key="admin")
    with TestClient(create_app(settings)) as http:
        auth = ChaosBankAuth("http://testserver", "chaos-client", "s3cret", http=http)
        client = ApiClient("chaosbank", auth=auth, http=http, sleep=lambda s: None)
        assert client.get("/settlements").status_code == 200
        old = auth.headers()
        http.post("/chaos", json={"rate_401": 1}, headers={"X-Admin-Key": "admin"})
        with pytest.raises(ApiError):  # every call 401s, so one refresh is not enough
            client.get("/settlements")
        http.post("/chaos", json={}, headers={"X-Admin-Key": "admin"})
        assert client.get("/settlements").status_code == 200
        assert auth.headers() != old


def test_chaosbank_bad_secret_fails_clearly() -> None:
    settings = Settings(client_secret="s3cret", admin_key="admin")
    with TestClient(create_app(settings)) as http:
        auth = ChaosBankAuth("http://testserver", "chaos-client", "wrong", http=http)
        with pytest.raises(ApiError, match="token request failed: 401"):
            auth.headers()

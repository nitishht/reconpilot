"""Auth for each API. Every class has headers() and refresh(), as base.Auth expects."""

import base64
import time
from collections.abc import Callable

import httpx

from reconpilot.clients.base import TIMEOUT_SECONDS, ApiError

# India data centre. Zoho docs: https://www.zoho.com/books/api/v3/oauth/
ZOHO_TOKEN_URL = "https://accounts.zoho.in/oauth/v2/token"
EARLY_REFRESH_SECONDS = 30  # get a new token a little before the old one runs out


class BasicAuth:
    """Razorpay: key id and secret on every call. Nothing to refresh."""

    def __init__(self, key_id: str, key_secret: str) -> None:
        pair = f"{key_id}:{key_secret}".encode()
        self._header = "Basic " + base64.b64encode(pair).decode()

    def headers(self) -> dict[str, str]:
        return {"Authorization": self._header}

    def refresh(self) -> bool:
        return False


class ApiKeyAuth:
    """OpenRouter: one fixed key as a bearer token. Nothing to refresh."""

    def __init__(self, api_key: str) -> None:
        self._header = f"Bearer {api_key}"

    def headers(self) -> dict[str, str]:
        return {"Authorization": self._header}

    def refresh(self) -> bool:
        return False


class TokenAuth:
    """Keeps one expiring token. Subclasses say how to fetch a new one."""

    scheme = "Bearer"

    def __init__(
        self, http: httpx.Client | None = None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.http = http or httpx.Client(timeout=TIMEOUT_SECONDS)
        self.clock = clock
        self._token: str | None = None
        self._expires_at = 0.0

    def fetch_token(self) -> tuple[str, float]:
        """Return (token, seconds it lasts)."""
        raise NotImplementedError

    def headers(self) -> dict[str, str]:
        if self._token is None or self.clock() >= self._expires_at - EARLY_REFRESH_SECONDS:
            self.refresh()
        return {"Authorization": f"{self.scheme} {self._token}"}

    def refresh(self) -> bool:
        token, lifetime = self.fetch_token()
        self._token = token
        self._expires_at = self.clock() + lifetime
        return True


class ChaosBankAuth(TokenAuth):
    """ChaosBank: POST /token with client id and secret. Tokens last 5 minutes."""

    def __init__(
        self,
        base_url: str,
        client_id: str,
        client_secret: str,
        http: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(http, clock)
        self.token_url = base_url.rstrip("/") + "/token"
        self.client_id = client_id
        self.client_secret = client_secret

    def fetch_token(self) -> tuple[str, float]:
        body = {"client_id": self.client_id, "client_secret": self.client_secret}
        response = self.http.post(self.token_url, json=body)
        if response.status_code != 200:
            raise ApiError("chaosbank", f"token request failed: {response.status_code}", 401)
        data = response.json()
        return data["access_token"], float(data["expires_in"])


class ZohoAuth(TokenAuth):
    """Zoho: swap the long-lived refresh token for a 1 hour access token.

    Zoho allows only about 10 refreshes per 10 minutes, so we keep the token
    until it is nearly expired instead of refreshing on every call.
    """

    scheme = "Zoho-oauthtoken"

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        http: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(http, clock)
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token

    def fetch_token(self) -> tuple[str, float]:
        data = zoho_token_call(
            self.http,
            {
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
        )
        return data["access_token"], float(data.get("expires_in", 3600))


def exchange_zoho_grant_code(
    code: str, client_id: str, client_secret: str, http: httpx.Client | None = None
) -> dict[str, str]:
    """Swap a Self Client grant code (valid a few minutes, single use) for tokens."""
    params = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    data = zoho_token_call(http or httpx.Client(timeout=TIMEOUT_SECONDS), params)
    if "refresh_token" not in data:
        raise ApiError("zoho", "no refresh token in reply; make a new grant code")
    return data


def zoho_token_call(http: httpx.Client, params: dict[str, str]) -> dict[str, str]:
    """Zoho takes these as query parameters. It can answer 200 with an "error" field."""
    response = http.post(ZOHO_TOKEN_URL, params=params)
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.status_code != 200 or "error" in data or "access_token" not in data:
        # Only the error code, never the reply body: it could hold a token.
        raise ApiError("zoho", f"token call failed: {response.status_code} {data.get('error')}")
    return data

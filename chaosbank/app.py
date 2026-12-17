"""ChaosBank API.

Run with:  uvicorn chaosbank.app:create_app --factory --port 8001

Settings come from environment variables:
  CHAOSBANK_CLIENT_ID      (default "chaos-client")
  CHAOSBANK_CLIENT_SECRET  needed for POST /token
  CHAOSBANK_ADMIN_KEY      needed for /chaos
If a secret is not set, the route that needs it answers 503.

Faults only happen on GET /settlements and GET /payments. They share one fault sequence.
/token, /chaos and /health never fail on purpose.
"""

import asyncio
import base64
import binascii
import hmac
import os
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from chaosbank.data import make_payments, make_settlements
from chaosbank.faults import ChaosConfig, FaultPicker

TOKEN_LIFETIME_SECONDS = 300
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
EXPIRED_HEADERS = {"WWW-Authenticate": 'Bearer error="invalid_token"'}

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class Settings:
    client_id: str = "chaos-client"
    client_secret: str | None = None
    admin_key: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            client_id=os.environ.get("CHAOSBANK_CLIENT_ID", "chaos-client"),
            client_secret=os.environ.get("CHAOSBANK_CLIENT_SECRET") or None,
            admin_key=os.environ.get("CHAOSBANK_ADMIN_KEY") or None,
        )


class TokenRequest(BaseModel):
    client_id: str
    client_secret: str


class ApiError(Exception):
    """Turned into a JSON error like {"error": "token_expired"}."""

    def __init__(self, status: int, code: str, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self.code = code
        self.headers = headers or {}


def encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"o:{offset}".encode()).decode()


def decode_cursor(cursor: str, total: int) -> int:
    try:
        text = base64.urlsafe_b64decode(cursor.encode()).decode()
        prefix, value = text.split(":")
        offset = int(value)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise ApiError(400, "bad_cursor") from None
    if prefix != "o" or offset < 0 or offset > total:
        raise ApiError(400, "bad_cursor")
    return offset


def same_secret(given: str | None, expected: str) -> bool:
    """Compare in constant time, so timing does not leak the secret."""
    return given is not None and hmac.compare_digest(given.encode(), expected.encode())


def create_app(
    settings: Settings | None = None,
    clock: Clock = time.time,
    sleep: Sleep = asyncio.sleep,
) -> FastAPI:
    settings = settings or Settings.from_env()
    settlements = make_settlements()
    payments = make_payments()
    faults = FaultPicker()
    tokens: dict[str, float] = {}  # token -> time it expires

    app = FastAPI(title="ChaosBank", description="A fake bank API that fails on purpose.")

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse({"error": exc.code}, status_code=exc.status, headers=exc.headers)

    def require_admin(admin_key: str | None) -> None:
        if settings.admin_key is None:
            raise ApiError(503, "admin_key_not_configured")
        if not same_secret(admin_key, settings.admin_key):
            raise ApiError(403, "bad_admin_key")

    def require_token(authorization: str | None) -> str:
        if not authorization or not authorization.startswith("Bearer "):
            raise ApiError(401, "missing_token", EXPIRED_HEADERS)
        token = authorization.removeprefix("Bearer ").strip()
        expires_at = tokens.get(token)
        if expires_at is None or clock() >= expires_at:
            tokens.pop(token, None)
            raise ApiError(401, "token_expired", EXPIRED_HEADERS)
        return token

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {"status": "ok", "total_rows": len(settlements), "total_payments": len(payments)}

    @app.post("/token")
    async def get_token(body: TokenRequest) -> dict[str, object]:
        if settings.client_secret is None:
            raise ApiError(503, "client_secret_not_configured")
        id_ok = hmac.compare_digest(body.client_id.encode(), settings.client_id.encode())
        secret_ok = same_secret(body.client_secret, settings.client_secret)
        if not (id_ok and secret_ok):
            raise ApiError(401, "bad_client_credentials")
        now = clock()
        for old in [t for t, exp in tokens.items() if exp <= now]:
            del tokens[old]
        token = secrets.token_urlsafe(32)
        tokens[token] = now + TOKEN_LIFETIME_SECONDS
        return {
            "access_token": token,
            "token_type": "bearer",
            "expires_in": TOKEN_LIFETIME_SECONDS,
        }

    @app.get("/chaos")
    async def read_chaos(x_admin_key: str | None = Header(None)) -> ChaosConfig:
        require_admin(x_admin_key)
        return faults.config

    @app.post("/chaos")
    async def set_chaos(config: ChaosConfig, x_admin_key: str | None = Header(None)) -> ChaosConfig:
        """Replace all fault settings. Fields you leave out go back to their defaults."""
        require_admin(x_admin_key)
        faults.configure(config)
        return faults.config

    async def serve_page(
        rows: list[dict[str, object]], limit: int, cursor: str | None, authorization: str | None
    ) -> dict[str, object]:
        """One page of rows, with the token check and the faults. Used by both lists."""
        token = require_token(authorization)
        offset = decode_cursor(cursor, len(rows)) if cursor else 0

        decision = faults.pick()
        if decision.error == "401":
            tokens.pop(token, None)  # the old token stops working, like a real expiry
            raise ApiError(401, "token_expired", EXPIRED_HEADERS)
        if decision.error == "429":
            retry_after = str(faults.config.retry_after_seconds)
            raise ApiError(429, "rate_limited", {"Retry-After": retry_after})
        if decision.error == "500":
            raise ApiError(500, "internal_error")
        if decision.error == "timeout":
            await sleep(faults.config.timeout_seconds)  # then answer as normal

        end = min(offset + limit, len(rows))
        start = max(offset - decision.duplicate_rows, 0)
        return {
            "data": rows[start:end],
            "next_cursor": encode_cursor(end) if end < len(rows) else None,
        }

    @app.get("/settlements")
    async def list_settlements(
        limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
        cursor: str | None = None,
        authorization: str | None = Header(None),
    ) -> dict[str, object]:
        return await serve_page(settlements, limit, cursor, authorization)

    @app.get("/payments")
    async def list_payments(
        limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
        cursor: str | None = None,
        authorization: str | None = Header(None),
    ) -> dict[str, object]:
        """Razorpay-style payments for the synthetic lane, so they can be fetched like real ones."""
        return await serve_page(payments, limit, cursor, authorization)

    return app

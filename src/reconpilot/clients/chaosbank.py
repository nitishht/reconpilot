"""ChaosBank, our fake bank API that fails on purpose. Code in chaosbank/."""

import os
from collections.abc import Iterator
from typing import Any

from reconpilot.clients.auth import ChaosBankAuth
from reconpilot.clients.base import ApiClient
from reconpilot.clients.pagination import Row, iter_cursor

PAGE_SIZE = 100  # ChaosBank's maximum


class ChaosBankClient:
    def __init__(self, base_url: str, client_id: str, client_secret: str, **options: Any) -> None:
        http = options.get("http")
        auth = ChaosBankAuth(base_url, client_id, client_secret, http=http)
        self.api = ApiClient("chaosbank", base_url, auth, **options)

    @classmethod
    def from_env(cls) -> "ChaosBankClient":
        return cls(
            os.environ["CHAOSBANK_BASE_URL"],
            os.environ.get("CHAOSBANK_CLIENT_ID", "chaos-client"),
            os.environ["CHAOSBANK_CLIENT_SECRET"],
        )

    def settlements(self, page_size: int = PAGE_SIZE) -> Iterator[Row]:
        """May repeat rows across pages (a ChaosBank fault). Dedupe by "id" downstream."""
        return iter_cursor(self.api, "/settlements", params={"limit": page_size})

    def payments(self, page_size: int = PAGE_SIZE) -> Iterator[Row]:
        """Synthetic Razorpay-style payments. May repeat rows too; dedupe by "id"."""
        return iter_cursor(self.api, "/payments", params={"limit": page_size})

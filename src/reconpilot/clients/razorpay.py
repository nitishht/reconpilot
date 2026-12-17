"""Razorpay test-mode API. Docs: https://razorpay.com/docs/api/"""

import os
from collections.abc import Iterator
from typing import Any

from reconpilot.clients.auth import BasicAuth
from reconpilot.clients.base import ApiClient
from reconpilot.clients.pagination import Row, iter_skip

BASE_URL = "https://api.razorpay.com/v1"
PAGE_SIZE = 100  # Razorpay's maximum


class RazorpayClient:
    def __init__(self, key_id: str, key_secret: str, **options: Any) -> None:
        self.api = ApiClient("razorpay", BASE_URL, BasicAuth(key_id, key_secret), **options)

    @classmethod
    def from_env(cls) -> "RazorpayClient":
        return cls(os.environ["RAZORPAY_KEY_ID"], os.environ["RAZORPAY_KEY_SECRET"])

    def orders(self, **filters: Any) -> Iterator[Row]:
        """Filters such as from= and to= (unix seconds) go straight to the API."""
        return iter_skip(self.api, "/orders", page_size=PAGE_SIZE, params=filters)

    def payments(self, **filters: Any) -> Iterator[Row]:
        return iter_skip(self.api, "/payments", page_size=PAGE_SIZE, params=filters)

    def refunds(self, **filters: Any) -> Iterator[Row]:
        return iter_skip(self.api, "/refunds", page_size=PAGE_SIZE, params=filters)

    def get_order(self, order_id: str) -> Row:
        return self.api.get(f"/orders/{order_id}").json()

    def create_order(self, amount_paise: int, receipt: str, currency: str = "INR") -> Row:
        """Not retried: there is no idempotency key, so a retry could make two orders."""
        body = {"amount": amount_paise, "currency": currency, "receipt": receipt}
        return self.api.post("/orders", json=body).json()

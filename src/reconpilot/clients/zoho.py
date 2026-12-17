"""Zoho Books API, India data centre. Docs: https://www.zoho.com/books/api/v3/"""

import os
from collections.abc import Iterator
from typing import Any

from reconpilot.clients.auth import ZohoAuth
from reconpilot.clients.base import ApiClient, ApiError
from reconpilot.clients.pagination import Row, iter_pages

BASE_URL = "https://www.zohoapis.in/books/v3"


class ZohoClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        organization_id: str,
        **options: Any,
    ) -> None:
        auth = ZohoAuth(client_id, client_secret, refresh_token, http=options.get("http"))
        self.api = ApiClient("zoho", BASE_URL, auth, **options)
        self.organization_id = organization_id

    @classmethod
    def from_env(cls, **options: Any) -> "ZohoClient":
        return cls(
            os.environ["ZOHO_CLIENT_ID"],
            os.environ["ZOHO_CLIENT_SECRET"],
            os.environ["ZOHO_REFRESH_TOKEN"],
            os.environ["ZOHO_ORG_ID"],
            **options,
        )

    def _list(self, path: str, items_key: str, filters: dict[str, Any]) -> Iterator[Row]:
        # Every Zoho Books call needs organization_id.
        params = {"organization_id": self.organization_id, **filters}
        return iter_pages(self.api, path, items_key=items_key, params=params)

    def invoices(self, **filters: Any) -> Iterator[Row]:
        return self._list("/invoices", "invoices", filters)

    def customer_payments(self, **filters: Any) -> Iterator[Row]:
        return self._list("/customerpayments", "customerpayments", filters)

    def contacts(self, **filters: Any) -> Iterator[Row]:
        return self._list("/contacts", "contacts", filters)

    # --- writes. These are never retried: Zoho has no idempotency keys, so a retry
    # could create a second invoice or payment. A failed run is rerun instead.

    def _post(self, path: str, body: Row | None = None, **params: str) -> Row:
        query = {"organization_id": self.organization_id, **params}
        data = self.api.request("POST", path, params=query, json=body).json()
        if data.get("code", 0) != 0:  # Zoho puts its own error code in the body
            raise ApiError("zoho", f"POST {path} failed: code {data.get('code')}")
        return data

    def create_contact(self, body: Row) -> Row:
        return self._post("/contacts", body)["contact"]

    def create_invoice(self, body: Row) -> Row:
        """Keep our invoice number instead of Zoho's own numbering."""
        return self._post("/invoices", body, ignore_auto_number_generation="true")["invoice"]

    def mark_invoice_sent(self, invoice_id: str) -> None:
        """New invoices are drafts, and a payment cannot be recorded against a draft."""
        self._post(f"/invoices/{invoice_id}/status/sent")

    def create_customer_payment(self, body: Row) -> Row:
        return self._post("/customerpayments", body)["payment"]

"""Zoho Books API, India data centre. Docs: https://www.zoho.com/books/api/v3/"""

import os
from collections.abc import Iterator
from typing import Any

from reconpilot.clients.auth import ZohoAuth
from reconpilot.clients.base import ApiClient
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
    def from_env(cls) -> "ZohoClient":
        return cls(
            os.environ["ZOHO_CLIENT_ID"],
            os.environ["ZOHO_CLIENT_SECRET"],
            os.environ["ZOHO_REFRESH_TOKEN"],
            os.environ["ZOHO_ORG_ID"],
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

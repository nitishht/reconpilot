"""Three ways APIs split long lists into pages. Each function yields rows one by one."""

from collections.abc import Callable, Iterator
from typing import Any

from reconpilot.clients.base import ApiClient

Row = dict[str, Any]


def iter_skip(
    client: ApiClient,
    path: str,
    *,
    items_key: str = "items",
    page_size: int = 100,
    params: dict[str, Any] | None = None,
) -> Iterator[Row]:
    """Razorpay style: ?count=100&skip=200. A short page means it was the last one."""
    skip = 0
    while True:
        query = {**(params or {}), "count": page_size, "skip": skip}
        rows = client.get(path, params=query).json()[items_key]
        yield from rows
        if len(rows) < page_size:
            return
        skip += len(rows)


def iter_pages(
    client: ApiClient,
    path: str,
    *,
    items_key: str,
    per_page: int = 200,
    params: dict[str, Any] | None = None,
) -> Iterator[Row]:
    """Zoho style: ?page=2&per_page=200, and the reply says page_context.has_more_page."""
    page = 1
    while True:
        query = {**(params or {}), "page": page, "per_page": per_page}
        body = client.get(path, params=query).json()
        rows = body[items_key]
        yield from rows
        # An empty page also ends the list, so a wrong "more" flag cannot loop forever.
        if not rows or not body.get("page_context", {}).get("has_more_page"):
            return
        page += 1


def chaosbank_next(body: Row) -> str | None:
    return body.get("next_cursor")


def hubspot_next(body: Row) -> str | None:
    return body.get("paging", {}).get("next", {}).get("after")


def iter_cursor(
    client: ApiClient,
    path: str,
    *,
    items_key: str = "data",
    cursor_param: str = "cursor",
    next_cursor: Callable[[Row], str | None] = chaosbank_next,
    params: dict[str, Any] | None = None,
) -> Iterator[Row]:
    """Cursor style: each reply holds a token for the next page. No token means done."""
    cursor: str | None = None
    while True:
        query = dict(params or {})
        if cursor:
            query[cursor_param] = cursor
        body = client.get(path, params=query).json()
        rows = body[items_key]
        yield from rows
        cursor = next_cursor(body)
        # An empty page also ends the list, so a stuck cursor cannot loop forever.
        if not rows or not cursor:
            return

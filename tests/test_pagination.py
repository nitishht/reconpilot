from collections.abc import Callable
from typing import Any

import httpx

from reconpilot.clients.base import ApiClient
from reconpilot.clients.pagination import hubspot_next, iter_cursor, iter_pages, iter_skip

ROWS = [{"id": n} for n in range(1, 251)]


def client_for(handler: Callable[[httpx.Request], dict[str, Any]]) -> tuple[ApiClient, list[dict]]:
    calls: list[dict] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(dict(request.url.params))
        return httpx.Response(200, json=handler(request))

    http = httpx.Client(base_url="https://api.test", transport=httpx.MockTransport(wrapped))
    return ApiClient("test", http=http, sleep=lambda s: None), calls


def test_skip_walks_until_a_short_page() -> None:
    def handler(request: httpx.Request) -> dict[str, Any]:
        skip, count = int(request.url.params["skip"]), int(request.url.params["count"])
        return {"entity": "collection", "items": ROWS[skip : skip + count]}

    client, calls = client_for(handler)
    rows = list(iter_skip(client, "/payments", params={"from": 1}))
    assert rows == ROWS
    assert [c["skip"] for c in calls] == ["0", "100", "200"]
    assert all(c["from"] == "1" and c["count"] == "100" for c in calls)


def test_skip_full_last_page_needs_one_empty_call() -> None:
    def handler(request: httpx.Request) -> dict[str, Any]:
        skip = int(request.url.params["skip"])
        return {"items": ROWS[:200][skip : skip + 100]}

    client, calls = client_for(handler)
    assert len(list(iter_skip(client, "/orders"))) == 200
    assert len(calls) == 3


def test_pages_follow_has_more_page() -> None:
    def handler(request: httpx.Request) -> dict[str, Any]:
        page, size = int(request.url.params["page"]), int(request.url.params["per_page"])
        chunk = ROWS[(page - 1) * size : page * size]
        return {"invoices": chunk, "page_context": {"has_more_page": page * size < len(ROWS)}}

    client, calls = client_for(handler)
    rows = list(iter_pages(client, "/invoices", items_key="invoices", per_page=100))
    assert rows == ROWS
    assert [c["page"] for c in calls] == ["1", "2", "3"]


def test_cursor_follows_next_cursor() -> None:
    def handler(request: httpx.Request) -> dict[str, Any]:
        start = int(request.url.params.get("cursor", "0"))
        end = min(start + 100, len(ROWS))
        return {"data": ROWS[start:end], "next_cursor": str(end) if end < len(ROWS) else None}

    client, calls = client_for(handler)
    assert list(iter_cursor(client, "/settlements", params={"limit": 100})) == ROWS
    assert "cursor" not in calls[0]
    assert [c.get("cursor") for c in calls] == [None, "100", "200"]


def test_cursor_hubspot_style() -> None:
    def handler(request: httpx.Request) -> dict[str, Any]:
        if "after" not in request.url.params:
            return {"results": ROWS[:2], "paging": {"next": {"after": "abc"}}}
        return {"results": ROWS[2:3]}

    client, _ = client_for(handler)
    rows = list(
        iter_cursor(
            client,
            "/crm/v3/objects/contacts",
            items_key="results",
            cursor_param="after",
            next_cursor=hubspot_next,
        )
    )
    assert rows == ROWS[:3]


def test_skip_stops_on_empty_first_page() -> None:
    client, calls = client_for(lambda request: {"items": []})
    assert list(iter_skip(client, "/orders")) == []
    assert len(calls) == 1


def test_pages_stop_on_empty_page_even_if_server_says_more() -> None:
    # A buggy server that always says has_more_page must not make us loop forever.
    client, calls = client_for(
        lambda request: {"invoices": [], "page_context": {"has_more_page": True}}
    )
    assert list(iter_pages(client, "/invoices", items_key="invoices")) == []
    assert len(calls) == 1


def test_cursor_stops_on_empty_page_even_with_a_cursor() -> None:
    client, calls = client_for(lambda request: {"data": [], "next_cursor": "same"})
    assert list(iter_cursor(client, "/settlements")) == []
    assert len(calls) == 1

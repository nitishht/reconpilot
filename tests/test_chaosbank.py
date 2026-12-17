from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from chaosbank.app import TOKEN_LIFETIME_SECONDS, Settings, create_app, decode_cursor, encode_cursor
from chaosbank.data import TOTAL_ROWS, make_payments, make_settlements
from chaosbank.faults import ChaosConfig, FaultPicker

ADMIN = {"X-Admin-Key": "test-admin-key"}
CREDS = {"client_id": "chaos-client", "client_secret": "test-secret"}


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


class FakeSleep:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def sleeper() -> FakeSleep:
    return FakeSleep()


@pytest.fixture
def client(clock: FakeClock, sleeper: FakeSleep) -> Iterator[TestClient]:
    settings = Settings(client_secret="test-secret", admin_key="test-admin-key")
    with TestClient(create_app(settings, clock=clock, sleep=sleeper)) as c:
        yield c


def auth(client: TestClient) -> dict[str, str]:
    response = client.post("/token", json=CREDS)
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def set_chaos(client: TestClient, **settings: object) -> None:
    assert client.post("/chaos", json=settings, headers=ADMIN).status_code == 200


def fetch_all_ids(
    client: TestClient, headers: dict[str, str], path: str = "/settlements"
) -> list[str]:
    """Walk every page. Only for runs with no error faults."""
    ids: list[str] = []
    cursor: str | None = None
    while True:
        params = {"limit": 100, **({"cursor": cursor} if cursor else {})}
        response = client.get(path, params=params, headers=headers)
        assert response.status_code == 200
        body = response.json()
        ids += [row["id"] for row in body["data"]]
        cursor = body["next_cursor"]
        if cursor is None:
            return ids


# --- data ---


def test_data_is_fixed_and_adds_up() -> None:
    rows = make_settlements()
    assert rows == make_settlements()
    assert len(rows) == TOTAL_ROWS == 500
    assert len({r["id"] for r in rows}) == 500
    for r in rows:
        assert r["net"] == r["amount"] - r["fee"] - r["tax"]
        assert r["lane"] == "synthetic"


def test_health_reports_total_rows(client: TestClient) -> None:
    assert client.get("/health").json() == {
        "status": "ok",
        "total_rows": 500,
        "total_payments": 508,
    }


# --- tokens ---


def test_token_needs_right_secret(client: TestClient) -> None:
    bad = client.post("/token", json={**CREDS, "client_secret": "wrong"})
    assert bad.status_code == 401
    good = client.post("/token", json=CREDS).json()
    assert good["token_type"] == "bearer"
    assert good["expires_in"] == 300


def test_token_routes_refuse_when_not_configured() -> None:
    with TestClient(create_app(Settings())) as c:
        assert c.post("/token", json=CREDS).status_code == 503
        assert c.get("/chaos", headers=ADMIN).status_code == 503


def test_settlements_need_a_token(client: TestClient) -> None:
    response = client.get("/settlements")
    assert response.status_code == 401
    assert response.json() == {"error": "missing_token"}
    response = client.get("/settlements", headers={"Authorization": "Bearer made-up"})
    assert response.json() == {"error": "token_expired"}


def test_token_expires_after_five_minutes(client: TestClient, clock: FakeClock) -> None:
    headers = auth(client)
    clock.now += TOKEN_LIFETIME_SECONDS - 1
    assert client.get("/settlements", headers=headers).status_code == 200
    clock.now += 1
    response = client.get("/settlements", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"error": "token_expired"}


# --- pagination ---


def test_cursor_pages_return_every_row_once(client: TestClient) -> None:
    ids = fetch_all_ids(client, auth(client))
    assert len(ids) == 500
    assert len(set(ids)) == 500


def test_default_page_size_and_limits(client: TestClient) -> None:
    headers = auth(client)
    assert len(client.get("/settlements", headers=headers).json()["data"]) == 50
    assert client.get("/settlements?limit=101", headers=headers).status_code == 422
    assert client.get("/settlements?limit=0", headers=headers).status_code == 422


def test_bad_cursor_is_400(client: TestClient) -> None:
    headers = auth(client)
    for cursor in ["not-base64!", encode_cursor(9999), "eDo1"]:  # "eDo1" is "x:5"
        response = client.get("/settlements", params={"cursor": cursor}, headers=headers)
        assert response.status_code == 400


def test_cursor_round_trip() -> None:
    assert decode_cursor(encode_cursor(150), 500) == 150


# --- chaos settings ---


def test_all_faults_start_at_zero(client: TestClient) -> None:
    config = client.get("/chaos", headers=ADMIN).json()
    for name in ["rate_401", "rate_429", "rate_500", "rate_timeout", "rate_duplicate"]:
        assert config[name] == 0


def test_chaos_needs_admin_key(client: TestClient) -> None:
    assert client.post("/chaos", json={"rate_500": 1}).status_code == 403
    response = client.post("/chaos", json={"rate_500": 1}, headers={"X-Admin-Key": "wrong"})
    assert response.status_code == 403
    assert client.get("/chaos", headers=ADMIN).json()["rate_500"] == 0


def test_chaos_rejects_rates_outside_0_to_1(client: TestClient) -> None:
    assert client.post("/chaos", json={"rate_500": 1.5}, headers=ADMIN).status_code == 422
    assert client.post("/chaos", json={"rate_429": -0.1}, headers=ADMIN).status_code == 422


# --- faults ---


def test_fault_429_sends_retry_after(client: TestClient) -> None:
    headers = auth(client)
    set_chaos(client, rate_429=1, retry_after_seconds=7)
    response = client.get("/settlements", headers=headers)
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "7"


def test_fault_500(client: TestClient) -> None:
    headers = auth(client)
    set_chaos(client, rate_500=1)
    response = client.get("/settlements", headers=headers)
    assert response.status_code == 500
    assert response.json() == {"error": "internal_error"}


def test_fault_401_kills_the_token_until_refresh(client: TestClient) -> None:
    headers = auth(client)
    set_chaos(client, rate_401=1)
    assert client.get("/settlements", headers=headers).status_code == 401
    set_chaos(client)  # faults off again
    assert client.get("/settlements", headers=headers).status_code == 401
    assert client.get("/settlements", headers=auth(client)).status_code == 200


def test_fault_timeout_waits_then_answers(client: TestClient, sleeper: FakeSleep) -> None:
    headers = auth(client)
    set_chaos(client, rate_timeout=1, timeout_seconds=12)
    response = client.get("/settlements", headers=headers)
    assert sleeper.calls == [12]
    assert response.status_code == 200


def test_fault_duplicates_repeat_rows_across_pages(client: TestClient) -> None:
    headers = auth(client)
    set_chaos(client, rate_duplicate=1)
    ids = fetch_all_ids(client, headers)
    assert len(ids) > 500
    assert len(set(ids)) == 500


def test_same_seed_gives_same_faults(client: TestClient) -> None:
    headers = auth(client)
    rates = {"rate_429": 0.2, "rate_500": 0.2, "rate_duplicate": 0.3, "seed": 7}

    def run() -> list[tuple[int, int]]:
        set_chaos(client, **rates)
        results = []
        for _ in range(40):
            r = client.get("/settlements", params={"cursor": encode_cursor(100)}, headers=headers)
            results.append((r.status_code, len(r.json().get("data", []))))
        return results

    first = run()
    assert first == run()
    assert {status for status, _ in first} == {200, 429, 500}


def test_picker_draws_the_same_count_whatever_the_rates() -> None:
    # Changing one rate must not shift the random sequence used by the others.
    a = FaultPicker(ChaosConfig(rate_500=0.5, seed=1))
    b = FaultPicker(ChaosConfig(rate_500=0.5, rate_429=0.0, rate_duplicate=1.0, seed=1))
    assert [a.pick().error for _ in range(30)] == [b.pick().error for _ in range(30)]


# --- payments ---


def test_settlements_link_to_payments() -> None:
    payment_ids = {p["id"] for p in make_payments()}
    assert {s["payment_id"] for s in make_settlements()} <= payment_ids


def test_payments_need_a_token(client: TestClient) -> None:
    assert client.get("/payments").status_code == 401


def test_payment_pages_return_every_payment_once(client: TestClient) -> None:
    ids = fetch_all_ids(client, auth(client), "/payments")
    assert len(ids) == len(set(ids)) == len(make_payments()) == 508


def test_payment_cursor_cannot_go_past_the_end(client: TestClient) -> None:
    headers = auth(client)
    response = client.get("/payments", params={"cursor": encode_cursor(509)}, headers=headers)
    assert response.status_code == 400
    response = client.get("/payments", params={"cursor": encode_cursor(508)}, headers=headers)
    assert response.json() == {"data": [], "next_cursor": None}


def test_payments_get_the_same_faults(client: TestClient) -> None:
    headers = auth(client)
    set_chaos(client, rate_429=1, retry_after_seconds=3)
    response = client.get("/payments", headers=headers)
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "3"
    set_chaos(client, rate_duplicate=1)
    ids = fetch_all_ids(client, headers, "/payments")
    assert len(ids) > len(set(ids)) == 508

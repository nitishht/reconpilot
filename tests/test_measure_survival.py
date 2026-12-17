from fastapi.testclient import TestClient

from chaosbank.app import Settings, create_app
from chaosbank.data import TOTAL_ROWS
from scripts.measure_survival import CLIENT_ID, fetch_ours, fetch_simple

ADMIN = {"X-Admin-Key": "admin"}


async def no_sleep(seconds: float) -> None:
    return None


def make_http() -> TestClient:
    settings = Settings(CLIENT_ID, "s3cret", "admin")
    return TestClient(create_app(settings, sleep=no_sleep))


def test_both_clients_get_everything_with_no_faults() -> None:
    with make_http() as http:
        assert len(set(fetch_simple(http, "s3cret"))) == TOTAL_ROWS
        assert len(set(fetch_ours(http, "s3cret", sleep=lambda s: None))) == TOTAL_ROWS


def test_ours_survives_faults_the_simple_client_does_not() -> None:
    faults = {"rate_401": 0.1, "rate_429": 0.2, "rate_500": 0.2, "rate_duplicate": 0.3, "seed": 3}
    with make_http() as http:
        http.post("/chaos", json=faults, headers=ADMIN)
        simple = fetch_simple(http, "s3cret")
        http.post("/chaos", json=faults, headers=ADMIN)
        waits: list[float] = []
        ours = fetch_ours(http, "s3cret", sleep=waits.append)
    assert len(set(simple)) < TOTAL_ROWS
    assert len(set(ours)) == TOTAL_ROWS
    assert len(ours) > len(set(ours))  # duplicates arrived, so dedupe downstream matters
    assert waits  # it really backed off, with a fake sleep

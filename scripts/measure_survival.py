"""How many ChaosBank rows survive the faults? A simple client against ours.

Starts ChaosBank on a local port (real network, real timeouts), with throwaway
secrets made here, so no .env is needed. For each seed both clients face the
same fault rates, and we count the unique settlement ids each one got.

Run:  python -m scripts.measure_survival
"""

import json
import secrets
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from chaosbank.app import Settings, create_app
from chaosbank.data import TOTAL_ROWS
from reconpilot.clients.base import TIMEOUT_SECONDS, ApiError
from reconpilot.clients.chaosbank import ChaosBankClient

CLIENT_ID = "chaos-client"
PAGE_SIZE = 50
SEEDS = list(range(1, 11))
FAULTS: dict[str, Any] = {
    "rate_401": 0.05,
    "rate_429": 0.10,
    "rate_500": 0.10,
    "rate_timeout": 0.05,
    "rate_duplicate": 0.20,
    "retry_after_seconds": 1,
    "timeout_seconds": 5,  # longer than our 3 second client timeout
}
RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"


def fetch_simple(http: httpx.Client, client_secret: str) -> list[str]:
    """What a quick script would do: one token, walk the pages, stop at the first error."""
    ids: list[str] = []
    try:
        token = http.post("/token", json={"client_id": CLIENT_ID, "client_secret": client_secret})
        headers = {"Authorization": f"Bearer {token.json()['access_token']}"}
        params: dict[str, Any] = {"limit": PAGE_SIZE}
        while True:
            response = http.get("/settlements", params=params, headers=headers)
            if response.status_code != 200:
                return ids
            body = response.json()
            ids += [row["id"] for row in body["data"]]
            if not body["next_cursor"]:
                return ids
            params["cursor"] = body["next_cursor"]
    except httpx.TimeoutException:
        return ids


def fetch_ours(
    http: httpx.Client, client_secret: str, sleep: Callable[[float], None] = time.sleep
) -> list[str]:
    """Our client. If it finally gives up, keep the rows it already had."""
    client = ChaosBankClient(str(http.base_url), CLIENT_ID, client_secret, http=http, sleep=sleep)
    ids: list[str] = []
    try:
        for row in client.settlements(page_size=PAGE_SIZE):
            ids.append(row["id"])
    except ApiError:
        pass
    return ids


def run_one(
    name: str,
    fetch: Callable[[httpx.Client], list[str]],
    base_url: str,
    set_faults: Callable[[], None],
) -> dict[str, Any]:
    calls = 0

    def count(request: httpx.Request) -> None:
        nonlocal calls
        calls += 1

    set_faults()  # same seed and rates, so the fault sequence starts fresh
    http = httpx.Client(
        base_url=base_url, timeout=TIMEOUT_SECONDS, event_hooks={"request": [count]}
    )
    started = time.perf_counter()
    ids = fetch(http)
    seconds = time.perf_counter() - started
    unique = len(set(ids))
    return {
        "client": name,
        "rows_received": len(ids),
        "unique_rows": unique,
        "duplicates_received": len(ids) - unique,
        "kept_percent": round(100 * unique / TOTAL_ROWS, 1),
        "complete": unique == TOTAL_ROWS,
        "http_calls": calls,
        "seconds": round(seconds, 1),
    }


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_chaosbank(settings: Settings) -> tuple[uvicorn.Server, str]:
    port = free_port()
    config = uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return server, f"http://127.0.0.1:{port}"


def git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
    )
    return result.stdout.strip() or "unknown"


def summarise(runs: list[dict[str, Any]], name: str) -> dict[str, Any]:
    mine = [r for r in runs if r["client"] == name]
    return {
        "runs": len(mine),
        "kept_percent": round(
            100 * sum(r["unique_rows"] for r in mine) / (TOTAL_ROWS * len(mine)), 1
        ),
        "complete_runs": sum(r["complete"] for r in mine),
        "duplicates_received": sum(r["duplicates_received"] for r in mine),
    }


def main() -> None:
    client_secret, admin_key = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    server, base_url = start_chaosbank(Settings(CLIENT_ID, client_secret, admin_key))
    runs: list[dict[str, Any]] = []
    try:
        for seed in SEEDS:

            def set_faults(seed: int = seed) -> None:
                body = {**FAULTS, "seed": seed}
                httpx.post(f"{base_url}/chaos", json=body, headers={"X-Admin-Key": admin_key})

            for name, fetch in [
                ("simple", lambda h: fetch_simple(h, client_secret)),
                ("ours", lambda h: fetch_ours(h, client_secret)),
            ]:
                result = {"seed": seed, **run_one(name, fetch, base_url, set_faults)}
                runs.append(result)
                print(
                    f"seed {seed:2d} {name:6s} kept {result['kept_percent']:5.1f}% "
                    f"calls {result['http_calls']:3d} in {result['seconds']}s"
                )
    finally:
        server.should_exit = True

    commit = git_commit()
    report = {
        "what": "Unique ChaosBank settlement rows kept under injected faults",
        "date": date.today().isoformat(),
        "commit": commit,
        "total_rows": TOTAL_ROWS,
        "page_size": PAGE_SIZE,
        "client_timeout_seconds": TIMEOUT_SECONDS,
        "faults": FAULTS,
        "seeds": SEEDS,
        "summary": {"simple": summarise(runs, "simple"), "ours": summarise(runs, "ours")},
        "runs": runs,
    }
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"survival_{report['date']}_{commit}.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    print(f"Saved {path.relative_to(RESULTS_DIR.parent)}")


if __name__ == "__main__":
    main()

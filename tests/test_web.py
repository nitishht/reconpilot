import json
from pathlib import Path

from fastapi.testclient import TestClient

from reconpilot.web.app import RECON_FILE, RESULTS_DIR, SURVIVAL_FILE, app, create_app

client = TestClient(app)


def read(name: str) -> dict:
    return json.loads((RESULTS_DIR / name).read_text(encoding="utf-8"))


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_returns_both_files_unchanged() -> None:
    response = client.get("/api/results")
    assert response.status_code == 200
    assert response.json() == {"survival": read(SURVIVAL_FILE), "recon_score": read(RECON_FILE)}


def test_home_shows_results_and_github_link() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    total = read(RECON_FILE)["total"]
    assert f"{total['tp']} of {total['planted']}" in response.text
    assert f"{read(SURVIVAL_FILE)['summary']['simple']['kept_percent']}% kept" in response.text
    assert "https://github.com/nitishht/reconpilot" in response.text


def test_page_numbers_come_from_the_files(tmp_path: Path) -> None:
    """Change the files and the page must change: nothing is typed into the HTML."""
    survival, recon = read(SURVIVAL_FILE), read(RECON_FILE)
    survival["summary"]["ours"]["kept_percent"] = 12.3
    recon["total"] = {"planted": 987, "tp": 654, "fp": 321, "fn": 333}
    recon["by_type"] = {"fee_mismatch": {"tp": 71, "fp": 82, "fn": 20}}
    (tmp_path / SURVIVAL_FILE).write_text(json.dumps(survival), encoding="utf-8")
    (tmp_path / RECON_FILE).write_text(json.dumps(recon), encoding="utf-8")

    page = TestClient(create_app(tmp_path)).get("/").text
    assert "12.3% kept" in page
    assert "654 of 987" in page
    assert "<td>91</td><td>71</td><td>20</td><td>82</td>" in page
    assert "37" not in page
    assert "100.0%" not in page


def test_score_total_is_the_sum_of_the_types() -> None:
    recon = read(RECON_FILE)
    for key in ("tp", "fp", "fn"):
        assert recon["total"][key] == sum(row[key] for row in recon["by_type"].values())
    assert recon["total"]["planted"] == recon["total"]["tp"] + recon["total"]["fn"]

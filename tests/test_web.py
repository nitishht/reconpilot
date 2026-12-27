import json
from pathlib import Path

from fastapi.testclient import TestClient

from reconpilot.web.app import (
    EVAL_FILE,
    FINDINGS_FILE,
    RECON_FILE,
    RESULTS_DIR,
    SURVIVAL_FILE,
    app,
    create_app,
    rupees,
)

client = TestClient(app)


def read(name: str) -> dict:
    return json.loads((RESULTS_DIR / name).read_text(encoding="utf-8"))


def create_page(folder: Path, survival: dict, recon: dict, findings: dict) -> str:
    """Write changed results to a folder and return the page made from them."""
    for name, data in [(SURVIVAL_FILE, survival), (RECON_FILE, recon), (FINDINGS_FILE, findings)]:
        (folder / name).write_text(json.dumps(data), encoding="utf-8")
    if not (folder / EVAL_FILE).exists():
        (folder / EVAL_FILE).write_text(json.dumps(read(EVAL_FILE)), encoding="utf-8")
    return TestClient(create_app(folder)).get("/").text


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_returns_the_files_unchanged() -> None:
    response = client.get("/api/results")
    assert response.status_code == 200
    assert response.json() == {
        "survival": read(SURVIVAL_FILE),
        "recon_score": read(RECON_FILE),
        "recon_findings": read(FINDINGS_FILE),
        "agent_eval": read(EVAL_FILE),
    }


def test_home_shows_results_and_github_link() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    total = read(RECON_FILE)["total"]
    assert f"{total['tp']} of {total['planted']}" in response.text
    assert f"{read(SURVIVAL_FILE)['summary']['simple']['kept_percent']}%" in response.text
    assert "https://github.com/nitishht/reconpilot" in response.text


def test_page_numbers_come_from_the_files(tmp_path: Path) -> None:
    """Change the files and the page must change: no result is typed into the HTML."""
    survival, recon, findings = read(SURVIVAL_FILE), read(RECON_FILE), read(FINDINGS_FILE)
    old_total = rupees(findings["total"]["value_paise"])
    survival["summary"]["ours"]["kept_percent"] = 12.3
    recon["total"] = {"planted": 987, "tp": 654, "fp": 321, "fn": 333}
    recon["by_type"] = {"fee_mismatch": {"tp": 71, "fp": 82, "fn": 20}}
    findings["total"]["value_paise"] = 123456789
    findings["by_type"]["fee_mismatch"]["example"]["invoice_number"] = "<b>INV</b>"
    page = create_page(tmp_path, survival, recon, findings)
    for text in ["12.3%", "654 of 987", ">91<", ">71<", ">82<", ">20<", "₹12,34,567.89"]:
        assert text in page
    for text in ["37 of 37", "100.0%", old_total, "<b>INV</b>"]:
        assert text not in page


def test_a_miss_or_false_alarm_is_marked_red(tmp_path: Path) -> None:
    survival, recon, findings = read(SURVIVAL_FILE), read(RECON_FILE), read(FINDINGS_FILE)
    assert 'class="bad"' not in create_page(tmp_path, survival, recon, findings)
    recon["total"]["fn"] = 1
    assert '<td class="bad">1</td>' in create_page(tmp_path, survival, recon, findings)


def test_payments_reconciled_is_checked_less_flagged() -> None:
    findings = read(FINDINGS_FILE)
    left = findings["rows_checked"]["payments"] - findings["payments_flagged"]
    assert f"Matched<b>{left}</b>" in client.get("/").text


def test_rupees_use_indian_commas() -> None:
    assert rupees(5) == "₹0.05"
    assert rupees(99999) == "₹999.99"
    assert rupees(100000) == "₹1,000.00"
    assert rupees(1234567890) == "₹1,23,45,678.90"


def test_findings_agree_with_the_score() -> None:
    score, findings = read(RECON_FILE)["by_type"], read(FINDINGS_FILE)
    rows = findings["by_type"]
    assert {k: r["count"] for k, r in rows.items()} == {
        k: s["tp"] + s["fp"] for k, s in score.items()
    }
    total = findings["total"]
    assert total["value_paise"] == sum(r["value_paise"] for r in rows.values())
    assert total["value_paise"] == total["money_gap_paise"] + total["records_gap_paise"]


def test_score_total_is_the_sum_of_the_types() -> None:
    recon = read(RECON_FILE)
    for key in ("tp", "fp", "fn"):
        assert recon["total"][key] == sum(row[key] for row in recon["by_type"].values())
    assert recon["total"]["planted"] == recon["total"]["tp"] + recon["total"]["fn"]


def test_eval_score_comes_from_its_file_and_links_to_it(tmp_path: Path) -> None:
    assert f'results/{EVAL_FILE}">scored 26 of 30 on a frozen eval' in client.get("/").text
    changed = {**read(EVAL_FILE), "total": {"passed": 7, "questions": 9, "model_errors": 0}}
    (tmp_path / EVAL_FILE).write_text(json.dumps(changed), encoding="utf-8")
    page = create_page(tmp_path, read(SURVIVAL_FILE), read(RECON_FILE), read(FINDINGS_FILE))
    assert "scored 7 of 9 on a frozen eval" in page

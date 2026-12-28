import hashlib
import html
import json
import re
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from reconpilot.matching import VALUE_RULES
from reconpilot.money import rupees
from reconpilot.web import home
from reconpilot.web.app import RESULTS_DIR, WEB_DIR, app, create_app
from reconpilot.web.home import BEFORE_FILE, EVAL_FILE, FINDINGS_FILE, RECON_FILE, SURVIVAL_FILE
from reconpilot.web.payments import flagged_payments
from reconpilot.web.treemap import Box, split

client = TestClient(app)


def read(name: str) -> dict:
    return json.loads((RESULTS_DIR / name).read_text(encoding="utf-8"))


def visible(page: str) -> str:
    """The page's text without tags, with single spaces."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def create_page(folder: Path, survival: dict, recon: dict, findings: dict) -> str:
    """Write changed results to a folder and return the page made from them."""
    for name, data in [(SURVIVAL_FILE, survival), (RECON_FILE, recon), (FINDINGS_FILE, findings)]:
        (folder / name).write_text(json.dumps(data), encoding="utf-8")
    for name in (EVAL_FILE, BEFORE_FILE):
        if not (folder / name).exists():
            (folder / name).write_text(json.dumps(read(name)), encoding="utf-8")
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
        "agent_eval_before": read(BEFORE_FILE),
    }


def test_home_shows_results_and_github_link() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    total = read(RECON_FILE)["total"]
    assert f"{total['tp']} of {total['planted']}" in response.text
    assert f"{read(SURVIVAL_FILE)['summary']['simple']['kept_percent']:g}%" in response.text
    assert "https://github.com/nitishht/reconpilot" in response.text


def test_home_says_what_it_is_and_links_to_the_live_demo() -> None:
    page = client.get("/").text
    assert "Case study:" in page
    assert '<a href="/app">Live demo</a>' in page


def test_page_numbers_come_from_the_files(tmp_path: Path) -> None:
    """Change the files and the page must change: no result is typed into the HTML."""
    survival, recon, findings = read(SURVIVAL_FILE), read(RECON_FILE), read(FINDINGS_FILE)
    old_total = rupees(findings["total"]["value_paise"])
    survival["summary"]["ours"]["kept_percent"] = 12.3
    recon["total"] = {"planted": 987, "tp": 654, "fp": 321, "fn": 333}
    recon["by_type"] = {"fee_mismatch": {"tp": 71, "fp": 82, "fn": 20}}
    findings["total"]["value_paise"] = 123456789
    findings["by_type"]["fee_mismatch"]["count"] = 4
    findings["value_rules"]["fee_mismatch"] = "<b>rule</b>"
    page = create_page(tmp_path, survival, recon, findings)
    for text in ["12.3%", "654 of 987", ">91<", ">71<", ">82<", ">20<", "₹12,34,567.89"]:
        assert text in page
    for text in ["37 of 37", ">100%<", old_total, "<b>rule</b>"]:
        assert text not in page


def test_a_miss_or_false_alarm_is_marked_red(tmp_path: Path) -> None:
    survival, recon, findings = read(SURVIVAL_FILE), read(RECON_FILE), read(FINDINGS_FILE)
    assert 'class="bad"' not in create_page(tmp_path, survival, recon, findings)
    recon["total"]["fn"] = 1
    assert '<td class="bad">1</td>' in create_page(tmp_path, survival, recon, findings)


def test_payments_reconciled_is_checked_less_flagged() -> None:
    findings = read(FINDINGS_FILE)
    left = findings["rows_checked"]["payments"] - findings["payments_flagged"]
    assert f"{left} payments match the books and the bank." in visible(client.get("/").text)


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
    assert f'results/{EVAL_FILE}">30 of 30</a>' in client.get("/").text
    changed = {**read(EVAL_FILE), "total": {"passed": 7, "questions": 9}, "date": "2027-01-02"}
    (tmp_path / EVAL_FILE).write_text(json.dumps(changed), encoding="utf-8")
    page = create_page(tmp_path, read(SURVIVAL_FILE), read(RECON_FILE), read(FINDINGS_FILE))
    assert f'results/{EVAL_FILE}">7 of 9</a>' in page
    assert "from the test on 2 Jan 2027" in page


def test_home_numbers_match_the_results_files() -> None:
    text = visible(client.get("/").text)
    survival, recon, findings = read(SURVIVAL_FILE), read(RECON_FILE), read(FINDINGS_FILE)
    checked, flagged = findings["rows_checked"]["payments"], findings["payments_flagged"]
    assert text.count(f"{flagged} don't.") == 1
    assert f"{rupees(findings['total']['value_paise'])} to look into" in text
    assert f"money gap is {rupees(findings['total']['money_gap_paise'])}" in text
    assert f"records gap is {rupees(findings['total']['records_gap_paise'])}" in text
    assert f"with {recon['total']['fp']} false alarms in {checked} payments" in text
    for name, client_name in [("ReconPilot", "ours"), ("Simple client", "simple")]:
        run = survival["summary"][client_name]
        assert f"{name}, all rows in {run['complete_runs']} of {run['runs']} runs" in text
    for group, score in read(EVAL_FILE)["by_group"].items():
        name = home.GROUP_NAMES[group]
        assert f"{name} {score['passed']} of {score['questions']}" in text


def test_strip_and_stacks_have_one_block_per_payment() -> None:
    page, findings = client.get("/").text, read(FINDINGS_FILE)
    strip = page.split('class="strip"')[1].split("</div>")[0]
    stacks = page.split('class="stacks"')[1].split("</ul>")[0]
    for kind, found in findings["by_type"].items():
        block = f'<i class="{kind}"></i>'
        assert strip.count(block) == stacks.count(block) == found["count"]
    share = 100 * findings["payments_flagged"] / findings["rows_checked"]["payments"]
    assert f"width:{share:.3f}%" in page


def test_money_map_boxes_are_to_scale() -> None:
    values = [p["value_paise"] for p in flagged_payments()]
    boxes = split(sorted(values, reverse=True), Box(0, 0, 640, 430))
    scale = 640 * 430 / sum(values)
    for value, box in zip(sorted(values, reverse=True), boxes, strict=True):
        assert abs(box.w * box.h - value * scale) < 0.01
        assert box.x > -0.01 and box.x + box.w < 640.01
        assert box.y > -0.01 and box.y + box.h < 430.01


def test_money_map_shows_all_payments_with_fees_at_the_bottom_right() -> None:
    page = home.money_map(flagged_payments())
    boxes = re.findall(r'<div class="(\w+)".*?left:([\d.]+)%;top:([\d.]+)%', page)
    assert len(boxes) == 37
    # The page says so in words, so it has to stay true.
    fees = [(float(x), float(y)) for kind, x, y in boxes if kind == "fee_mismatch"]
    assert len(fees) == 6 and all(x > 85 and y > 90 for x, y in fees)


def test_eval_blocks_show_which_questions_failed() -> None:
    page = client.get("/").text
    questions = read(EVAL_FILE)["questions"]
    for q in questions:
        shown = f'title="{q["id"]}: right"' if q["passed"] else f'title="{q["id"]}: wrong" class="f'
        assert shown in page
    assert page.count('class="failed"') == sum(not q["passed"] for q in questions)


def test_home_shows_the_score_before_the_fixes_and_the_limits() -> None:
    page = client.get("/").text
    assert f'results/{BEFORE_FILE}">26 before fixes</a>' in page
    text = visible(page)
    assert "one run of 30 questions I wrote myself, on synthetic data" in text
    assert "not fully blind: I had read the 4 earlier failures" in text


def test_block_note_fits_the_score() -> None:
    page = client.get("/").text
    assert "One block is one question.</p>" in page and "utlined" not in page
    assert home.block_note({"passed": 26, "questions": 30}) == " Outlined blocks failed."
    before = home.eval_rows(read(BEFORE_FILE))
    assert before.count('class="failed"') == 4


def test_example_question_and_answer_are_the_ones_from_the_eval() -> None:
    """The question's words are not in the results file, so check them against the frozen list."""
    listed = yaml.safe_load(Path("evals/questions.yaml").read_text(encoding="utf-8"))
    question = next(q["question"] for q in listed if q["id"] == home.EXAMPLE_QUESTION_ID)
    answer = next(
        q["answer"] for q in read(EVAL_FILE)["questions"] if q["id"] == home.EXAMPLE_QUESTION_ID
    )
    page = client.get("/").text
    assert f"<strong>{question}</strong>" in page
    shown = page.split('id="example-answer">')[1].split("</p>")[0]
    assert re.sub(r"<[^>]+>", "", shown) == answer
    assert re.findall(r'class="hit">(₹[^<]+)', shown) == ["₹209.40", "₹139.60"]


def test_home_keeps_the_details_closed_and_complete() -> None:
    page = client.get("/").text
    assert page.count("<details>") == 3 and "<details open" not in page
    assert all(rule in page for rule in VALUE_RULES.values())
    assert "expired token (401) 5%" in page
    assert "Measured 26 Dec 2026" in page and "Measured 23 Dec 2026" in page


def test_footer_says_where_everything_comes_from() -> None:
    footer = visible(client.get("/").text.split("<footer")[1])
    for heading in ("The shop", "The records", "The numbers", "Built by Nitish T"):
        assert heading in footer
    assert "all data is synthetic" in footer
    assert "No Razorpay payments are counted." in footer
    assert "Counts come from the Databricks run." in footer


def test_css_and_js_links_carry_the_hash_of_the_file() -> None:
    for path, count in [("/", 2), ("/app", 3)]:
        page = client.get(path).text
        links = re.findall(r'(?:href|src)="/static/([^"]+\.(?:css|js)[^"]*)"', page)
        assert len(links) == count
        for link in links:
            name, version = link.split("?v=")
            content = (WEB_DIR / "static" / name).read_bytes()
            assert version == hashlib.sha256(content).hexdigest()[:8]
            assert client.get(f"/static/{link}").content == content
        assert 'href="/static/fonts/archivo-latin.woff2"' in page  # same link as in the CSS


def test_browsers_must_check_static_files_for_a_newer_one() -> None:
    first = client.get("/static/home.css")
    assert first.headers["cache-control"] == "no-cache"
    again = client.get("/static/home.css", headers={"If-None-Match": first.headers["etag"]})
    assert (again.status_code, again.headers["cache-control"]) == (304, "no-cache")


def test_fonts_are_ours_and_come_with_their_licences() -> None:
    base = client.get("/static/base.css").text
    for font in re.findall(r"url\((fonts/[^)]+)\)", base):
        assert client.get(f"/static/{font}").content[:4] == b"wOF2"
    assert len(list((WEB_DIR / "static" / "fonts").glob("*OFL.txt"))) == 2
    pages = client.get("/").text + client.get("/app").text + base
    assert "fonts.googleapis" not in pages and "cdn." not in pages

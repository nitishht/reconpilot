"""Runs the workspace in a real browser: only the question buttons may call the agent."""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastapi.responses import HTMLResponse

from reconpilot.agent import tools
from reconpilot.agent.loop import AgentResult
from reconpilot.web import app as web

# Opens every payment, "Next payment" and the list. Then it asks one real question.
SCRIPT = """
const frame = document.querySelector("iframe");
const wait = ms => new Promise(done => setTimeout(done, ms));
const count = async () => (await (await fetch("/asked")).json()).length;
frame.onload = async () => {
  const page = frame.contentDocument;
  const seen = new Set();
  for (const item of page.querySelectorAll(".item")) {
    item.click();
    seen.add(page.querySelector("#which").textContent);
  }
  page.querySelector("#next").click();
  page.querySelector("#list-toggle").click();
  await wait(100);
  const before = await count();
  page.querySelector('[data-invoice="INV-000047"]').click();
  page.querySelector("#why").click();
  while (!page.querySelector(".message .records li")) await wait(20);
  const report = {
    opened: seen.size,
    before,
    after: await count(),
    steps: page.querySelector(".steps").textContent,
    answer: page.querySelector(".message .answer").textContent,
    marked: [...page.querySelectorAll(".answer .hit")].map(e => [e.textContent, e.dataset.no]),
    bold: page.querySelectorAll(".message b").length,
  };
  while (page.querySelector("#why").disabled) await wait(20);
  page.querySelector("#ask-input").value = "hi";
  page.querySelector("#ask-form").requestSubmit();
  const hello = page.querySelectorAll(".message")[1];
  report.focused = page.activeElement === hello;
  report.outline = frame.contentWindow.getComputedStyle(hello).outlineStyle;
  while (!hello.querySelector(".answer").textContent) await wait(20);
  report.helloSteps = hello.querySelector(".steps").textContent;
  report.helloRecords = hello.querySelectorAll(".records li").length;
  document.querySelector("pre").textContent = JSON.stringify(report);
};
"""
ANSWER = "The bank took ₹209.40, not ₹139.60. That is ₹69.80 more, or <b>₹1,209.40</b>."


def find_chrome() -> str | None:
    windows = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    names = ("google-chrome", "chromium", "chrome")
    return next((p for n in names if (p := shutil.which(n))), None) or (
        str(windows) if windows.exists() else None
    )


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, list[str]]]:
    asked: list[str] = []

    def fake_agent(question: str) -> AgentResult:
        asked.append(question)
        if question.startswith("hi"):
            return AgentResult("Hello!", [], 0, "answered")
        step = {"step": 1, "tool": "get_record", "args": '{"id": "INV-000047"}', "error": None}
        return AgentResult(ANSWER, [step], 1, "answered", ["INV-000047"])

    tools.DRAFTS.clear()
    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setattr(web, "run_agent", fake_agent)
    app = web.create_app()
    app.get("/asked")(lambda: asked)
    html = f'<iframe src="/app" width="390" height="800"></iframe><pre></pre><script>{SCRIPT}'
    app.get("/check", response_class=HTMLResponse)(lambda: f"{html}</script>")

    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}", asked
    server.should_exit = True
    thread.join(timeout=5)


def test_selecting_a_payment_never_calls_ask(site: tuple[str, list[str]], tmp_path: Path) -> None:
    chrome = find_chrome()
    if not chrome:
        assert not os.environ.get("CI"), "CI must run this test, so it needs Chrome"
        pytest.skip("needs Chrome")
    url, asked = site
    flags = ["--headless", "--disable-gpu", "--no-first-run", "--virtual-time-budget=15000"]
    if os.environ.get("CI"):
        flags.append("--no-sandbox")  # GitHub's runner has no sandbox; the page is our own
    page = subprocess.run(
        [chrome, *flags, f"--user-data-dir={tmp_path}", "--dump-dom", f"{url}/check"],
        check=False,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    ).stdout
    found = re.search(r"<pre>(\{.*?\})</pre>", page, re.DOTALL)
    assert found, page[-500:]
    report = json.loads(found[1].replace("&lt;", "<").replace("&gt;", ">"))

    assert report["opened"] == 37
    assert report["before"] == 0  # all 37 opened, and no question used
    assert report["after"] == 1
    assert asked == ["Why is INV-000047 flagged?", "hi (open payment: INV-000047)"]
    # The steps and the answer are the agent's own, shown as plain text.
    assert report["steps"] == "Opened INV-000047"
    assert report["answer"] == ANSWER
    assert report["bold"] == 0
    # A greeting needs no records, so nothing is said about them.
    assert (report["helloSteps"], report["helloRecords"]) == ("", 0)
    assert (report["focused"], report["outline"]) == (True, "none")
    # Only amounts that are in the records below are marked, with that record's number.
    assert report["marked"] == [["₹209.40", "3"], ["₹139.60", "2"]]


def test_the_script_calls_ask_in_one_place_only() -> None:
    code = (web.WEB_DIR / "static" / "app.js").read_text(encoding="utf-8")
    assert code.count('fetch("/ask"') == 1

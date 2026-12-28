"""The case study at /, the accountant's workspace at /app, and the agent's endpoints.

Every number on the case study is read from the files in results/.

Run locally:  uvicorn reconpilot.web.app:app --reload --env-file .env
"""

from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from reconpilot.agent.llm import is_configured
from reconpilot.agent.loop import run_agent
from reconpilot.agent.tools import DRAFTS
from reconpilot.clients.base import ApiError
from reconpilot.web.home import load_results, render_home
from reconpilot.web.security import (
    ASKS_PER_DAY,
    ASKS_PER_HOUR,
    DAY,
    HOUR,
    RateLimit,
    check_admin,
    visitor_ip,
)
from reconpilot.web.static_files import STATIC_DIR, CheckedStaticFiles, add_versions
from reconpilot.web.workspace import render_workspace

Row = dict[str, Any]

RESULTS_DIR = Path(__file__).resolve().parents[3] / "results"
WEB_DIR = Path(__file__).parent


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=300)


def create_app(results_dir: Path = RESULTS_DIR) -> FastAPI:
    results = load_results(results_dir)  # a missing file stops the app at start, not later
    page = add_versions(render_home(results))
    workspace_page = add_versions(render_workspace(ASKS_PER_HOUR))
    app = FastAPI(title="ReconPilot")
    app.mount("/static", CheckedStaticFiles(directory=STATIC_DIR))
    visitor_limit = RateLimit(
        ASKS_PER_HOUR,
        HOUR,
        f"You've asked {ASKS_PER_HOUR} questions this hour; try later.",
    )
    total_limit = RateLimit(
        ASKS_PER_DAY, DAY, "The agent has reached its daily question limit; try tomorrow."
    )

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return page

    @app.get("/app", response_class=HTMLResponse)
    def workspace() -> str:
        return workspace_page

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/results")
    def api_results() -> dict[str, Row]:
        return results

    # Read only: looking here does not use up a question.
    @app.get("/limits")
    def limits(request: Request) -> Row:
        return {
            "per_hour": ASKS_PER_HOUR,
            "left": visitor_limit.left(visitor_ip(request)),
            "daily_limit_reached": total_limit.left("everyone") == 0,
        }

    @app.post("/ask")
    def ask(body: Question, request: Request) -> Row:
        # The visitor check comes first, so a blocked visitor cannot use up the total.
        visitor_limit.check(visitor_ip(request))
        total_limit.check("everyone")
        if not is_configured():
            raise HTTPException(503, "The agent is not set up on this server.")
        try:
            return asdict(run_agent(body.question))
        except ApiError as error:
            if error.status == 429:  # the model provider's limit, not ours
                raise HTTPException(
                    503, "The AI model has no free quota left right now. Try again later."
                ) from error
            raise HTTPException(502, "The model did not answer. Try again later.") from error

    @app.get("/drafts")
    def list_drafts() -> list[Row]:
        return list(DRAFTS.values())

    # Only a person calls this. The agent has no tool for it.
    @app.post("/drafts/{draft_id}/approve")
    def approve_draft(draft_id: str, x_admin_token: str | None = Header(None)) -> Row:
        check_admin(x_admin_token)
        if draft_id not in DRAFTS:
            raise HTTPException(404, "No such draft.")
        DRAFTS[draft_id]["status"] = "approved"
        return DRAFTS[draft_id]

    return app


app = create_app()

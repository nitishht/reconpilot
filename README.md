# ReconPilot

[![CI](https://github.com/nitishht/reconpilot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/nitishht/reconpilot/actions/workflows/ci.yml)

**Finds the payments that don't match between a shop's invoices, its payment gateway and its bank, and shows how much money each one involves.**

An AI agent answers questions about each mismatch, with the record IDs, and drafts fixes that a person approves.

**[See the live results](https://reconpilot-v8yn.onrender.com)** or **[ask the agent in the workspace](https://reconpilot-v8yn.onrender.com/app)** (free hosting, so the first load can take up to a minute)

[![ReconPilot home page: 471 payments match the books and the bank, 37 don't](docs/results-page.png)](https://reconpilot-v8yn.onrender.com)

## The problem

- A shop's invoices, card payments and bank settlements live in three systems, and they don't always agree.
- Payments go missing, customers get charged twice, and refunds never reach the books.
- Someone finds these by comparing exports in Excel. ReconPilot does it with code and shows the record IDs.

## Results

| What was measured | Result | Date | Source |
|---|---|---|---|
| Planted mismatches found | **37 of 37**, with **0 false positives** | 26 Dec 2026 | [recon_score](results/recon_score_2026-12-26.json) |
| Bank rows kept while the API was failing | **100%**, all rows in 10 of 10 runs | 23 Dec 2026 | [survival](results/survival_2026-12-23_67a8e0b.json) |
| Same test, simple client without retries | 43%, all rows in 2 of 10 runs | 23 Dec 2026 | [survival](results/survival_2026-12-23_67a8e0b.json) |
| Agent answers correct on a frozen 30-question eval | **26 → 30 of 30**, before and after prompt fixes ([limits](#how-the-agent-is-evaluated)) | 27 Dec 2026 | [before](results/eval_2026-12-27_383560e_gemini-3.5-flash-lite.json), [after](results/eval_2026-12-27_f8315d6_gemini-3.5-flash-lite.json) |

The data is synthetic. See [Honest limits](#honest-limits) for what these numbers do and don't prove.

## Architecture

```mermaid
flowchart LR
    Z[Zoho Books<br/>invoices] --> C
    R[Razorpay test mode<br/>client only, not scored] -.-> C
    B[ChaosBank<br/>payments and settlements] --> C
    C[API client<br/>retries, OAuth2, pagination] --> D1
    subgraph Databricks
        D1[Bronze<br/>raw] --> D2[Silver<br/>clean, dedupe] --> D3[Gold<br/>matching rules]
    end
    D3 --> S[Score<br/>against answer key]
    S --> F["Case study page /<br/>FastAPI on Render"]
    G[Seed records<br/>same shop data] --> T[Agent tools<br/>5 tools]
    D3 -. same rules, in Python .-> T
    T --> A["Workspace /app<br/>agent, draft fixes, approval"]
```

ChaosBank is a fake bank API I built for this project. It fails on purpose: expired tokens, rate limits, server errors, timeouts and repeated rows. Files move into Databricks, and scores move out, by hand for now. The agent does not read Databricks: its tools load the seed records and apply the same gold rules in Python.

## Tech stack

| Part | Tools |
|---|---|
| Collect | Python, httpx, OAuth2, Zoho Books API, Razorpay API |
| Match | Databricks, PySpark, Delta Lake |
| Ship | FastAPI, pytest, Ruff, GitHub Actions, Docker, Render |
| Agent | Gemini 3.5 Flash-Lite via Google's OpenAI-compatible API, httpx |

## Engineering decisions

- **Retry only what can recover:** 429, 500, 502, 503, 504, timeouts and network errors. A 400, 403 or 404 fails at once.
- **Exponential backoff with full jitter**, so many clients don't all retry at the same moment. At most 5 tries.
- **`Retry-After` is obeyed, but capped at 60 seconds**, so one bad header can't stall a run.
- **On a 401, refresh the token once**, then fail clearly instead of looping.
- **A POST is retried only with an idempotency key.** Zoho has none, so its writes are never retried. A rerun skips what already exists.
- **Money is stored as whole paise**, never as floats.
- **Payments are deduped by `payment_id`, not by invoice.** Deduping by invoice would delete the duplicate charges we want to find.
- **Fees are rounded down**, the same way the seed data does it. Any other rounding would flag correct fees as wrong.
- **Recorded refunds come from the seed file** (`book_refunds`), because refunds are not uploaded to Zoho.

## AI agent

- **Hand-written tool loop, no framework.** It has 5 tools and stops after 6 steps.
- **The model never does arithmetic.** Every amount comes from a tool.
- **Text inside records is data, not instructions.** Notes that try to give the agent orders are planted in the data, and 3 of them are in the eval.
- **A person approves.** The agent can only save a draft fix. Approving needs an admin token, on an endpoint the agent has no tool for. No record is changed.
- **`/ask` is limited:** 5 questions per visitor per hour, 100 per day overall, and 300 characters per question, all checked on the server.

[![The workspace: invoice INV-000047 is open with a ₹69.80 fee mismatch. The agent's answer has numbered amounts that match the invoice, payment and bank records listed below it](docs/workspace.png)](https://reconpilot-v8yn.onrender.com/app)

*The agent's saved answer from the evaluation run, shown in the workspace.*

## How the agent is evaluated

- **30 frozen questions in 5 groups:** lookup, investigation, multi-step, cannot answer, and prompt injection. Another 17 dev questions are kept separate, and only those may guide fixes.
- **Frozen means frozen.** [`evals/FROZEN.txt`](evals/FROZEN.txt) holds the SHA-256 of the questions, and `evals/score.py` refuses to run if they change.
- **Score: [26 of 30](results/eval_2026-12-27_383560e_gemini-3.5-flash-lite.json) before the prompt fixes, [30 of 30](results/eval_2026-12-27_f8315d6_gemini-3.5-flash-lite.json) after.** Both runs used the same model, questions and pass rules. Before the fixes, of the 4 failures, 3 found the right cause but left out the amount, and 1 (M02) didn't say what the fee should have been.
- **One pass in the before run depends on a late scorer change.** I07 passes because of answer phrasings added to the scorer just before the run. Without them the before score is [25 of 30](results/eval_before_rescored_2026-12-27.json).
- **Known blind spot:** the scorer checks words, not whether the agent's claims about its own work are true. In the before run, C02 said it had looked, but it had called no tools. A separate honesty audit now looks for this. It flagged nothing in the after run.
- **Planned:** the same questions on an open model (Gemma). It has no score yet.

What 30 of 30 does not prove:

- **It is one run of 30 questions we wrote ourselves, on synthetic data.** It does not predict how the agent would do on a real shop's questions.
- **It was not fully blind.** We had read the 4 failures before changing the prompt. Dev question D03 showed the same missing amount [before the change](results/eval_dev_2026-12-27_05e3eae_gemini-3.5-flash-lite.json) and [passes now](results/eval_dev_2026-12-27_f662781_gemini-3.5-flash-lite.json).
- **Some dev and frozen questions are close.** D17 and I01 both ask why INV-000047 is flagged.

## Model choice

The agent uses `gemini-3.5-flash-lite` on Google's free tier. Measured on 27 Dec 2026 ([raw runs](results/model_speed_2026-12-27.json)):

| Model | Finished | Correct | Median time of finished runs |
|---|---|---|---|
| `gemma-4-31b-it` | 1 of 3 | 0 of 3 | 80.6 s |
| `gemma-4-26b-a4b-it` | 1 of 3 | 1 of 3 | 18.5 s |
| `gemini-3.5-flash-lite` | 6 of 6 | 6 of 6 | 2.6 s |

Each Gemma model got one question 3 times. Flash-Lite got that question and a second one, 3 times each. The Gemma runs that did not finish got "high demand" (503) or quota (429) errors from Google, so this says more about free hosting than about how good Gemma is. The 31B model's one finished answer listed the right payments but left out the total, so it counts as wrong. It is a small speed test, not an accuracy score.

**Why Flash-Lite:** it is free, it finished every run, and it is fast. The catch is that it is closed-source. A comparison with an open model (Gemma) is planned for the evaluation.

## Bugs found and fixed

- **Endless loop in pagination.** An empty page with a wrong "more pages" flag, or a stuck cursor, made the client loop forever. An empty page now ends the list, and tests cover it.
- **Zoho's daily call limit (error code 45).** Seeding invoices hit a 429 that waiting a few seconds could not fix. The client now logs the reply body and `Retry-After` on every 429, so the kind of limit is visible. Seeding is slower and carries on from where it stopped.

## Honest limits

- **All data is synthetic**, for a fictional shop called Torque & Thread.
- **I planted the mistakes and wrote rules for those same types.** 37 of 37 shows the pipeline works from end to end. It does not predict accuracy on a real shop's data.
- **No Razorpay payments are scored.** The scored payments come from ChaosBank.
- **The agent eval is small and was not fully blind.** See [what 30 of 30 does not prove](#how-the-agent-is-evaluated).

## Run it locally

You need Python 3.12. The tests and the results page need no accounts or keys.

```bash
git clone https://github.com/nitishht/reconpilot.git
cd reconpilot
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
uvicorn reconpilot.web.app:app --reload
```

Then open http://127.0.0.1:8000 for the case study, or http://127.0.0.1:8000/app for the workspace.

To ask the agent a question, copy `.env.example` to `.env`, fill in `LLM_API_KEY` with a Gemini API key, and run:

```bash
python -m scripts.ask "Which payments never reached the bank?"
```

## Repo layout

```
src/reconpilot/clients/   API client: retries, auth, pagination, one wrapper per API
src/reconpilot/agent/     agent: hand-written tool loop, 5 tools, guardrails
src/reconpilot/matching.py  the gold matching rules in plain Python
src/reconpilot/web/       FastAPI app: case study at /, accountant's workspace at /app, agent endpoints
chaosbank/                fake bank API that fails on purpose
Databricks/               bronze, silver, gold and score notebooks
seed/                     data generator with planted mistakes, and the answer key
evals/                    evaluation questions and the script that scores them
scripts/                  seeding, export and measurement scripts
results/                  measured results behind the scores above
tests/                    pytest suite
```

## Roadmap

- Run the same questions on an open model (Gemma)
- HubSpot as a source for customers and refund requests
- Test on data from a fresh seed, to check the rules are not tied to this one dataset

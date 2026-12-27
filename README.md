# ReconPilot

[![CI](https://github.com/nitishht/reconpilot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/nitishht/reconpilot/actions/workflows/ci.yml)

**Finds the payments that don't match between a shop's invoices, its payment gateway and its bank, and shows how much money each one involves.**

**[See the live results](https://reconpilot-v8yn.onrender.com)** (free hosting, so the first load can take up to a minute)

[![ReconPilot results page: 471 payments agree with the books and the bank, 37 don't](docs/results-page.png)](https://reconpilot-v8yn.onrender.com)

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
    S --> F[FastAPI page<br/>on Render]
```

ChaosBank is a fake bank API I built for this project. It fails on purpose: expired tokens, rate limits, server errors, timeouts and repeated rows. Files move into Databricks, and scores move out, by hand for now.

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
- **The AI agent is new and not evaluated yet.** It has no accuracy score, so none is claimed here. It can save draft fixes, but it cannot approve them or change a record.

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
results/                  measured results; every number above comes from here
tests/                    pytest suite
```

## Roadmap

- 30-question evaluation of the agent, frozen before the first scored run
- HubSpot as a source for customers and refund requests
- Test on data from a fresh seed, to check the rules are not tied to this one dataset

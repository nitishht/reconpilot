# ReconPilot (draft)

Payment reconciliation agent for a fictional motorcycle gear shop, "Torque & Thread".
It finds money that does not match between invoices, payments and bank settlements,
explains why with evidence, and drafts a fix for a human to approve.

## About the data

- All shop data is fictional. Every row has a `lane`: `synthetic` or `live_test`.
- Invoices come from Zoho Books, plus a seed file for the ones kept outside Zoho.
- **Recorded refunds (`book_refunds.csv`) come from the seed, not from Zoho**, because we
  don't upload refunds to Zoho. A refund is "not in the books" if it is missing from this file.
- `answer_key.csv` lists the planted mismatches. It is used only to score the matching rules.
  The agent never sees it.

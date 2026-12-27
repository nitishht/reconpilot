# Decisions

## Thu 17 Dec 2026
- Seed data: 497 invoices, 508 Razorpay payments, 500 bank settlements, 37 planted mismatches. Sizes are worked out so the bank has exactly 500 rows.
- Only 150 invoices (5 customers) go to Zoho, because of free plan caps. The other 347 stay in `seed/data/invoices.json` as a books file. Each invoice says which with `books`.
- Simplified on purpose: one settlement row per payment, refunds are not taken out of settlements, and payment rows carry the order receipt.
- `scripts/seed_zoho.py` uploads with plain POSTs that are never retried (Zoho has no idempotency keys). A rerun skips what exists, so a failed run is fixed by running again.

## Sun 27 Dec 2026
- New design for `/` and `/app`. Python builds every amount and status from the records, and the browser only shows them, so the page never does sums.
- Choosing a payment never calls the agent, because each visitor has only 5 questions an hour. A test in a real browser opens all 37 and checks this.
- The home page reads the score from `EVAL_FILE` in `web/home.py`. Pointing it at a new file also changes "before fixes" to "after fixes".

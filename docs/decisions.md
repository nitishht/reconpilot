# Decisions

## Thu 17 Dec 2026
- Seed data: 497 invoices, 508 Razorpay payments, 500 bank settlements, 37 planted mismatches. Sizes are worked out so the bank has exactly 500 rows.
- Only 150 invoices (5 customers) go to Zoho, because of free plan caps. The other 347 stay in `seed/data/invoices.json` as a books file. Each invoice says which with `books`.
- Simplified on purpose: one settlement row per payment, refunds are not taken out of settlements, and payment rows carry the order receipt.
- `scripts/seed_zoho.py` uploads with plain POSTs that are never retried (Zoho has no idempotency keys). A rerun skips what exists, so a failed run is fixed by running again.

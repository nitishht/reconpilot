"""Fixed, fictional settlement rows.

The same seed always gives the same 500 rows, so data loss can be measured:
a client that works perfectly sees exactly TOTAL_ROWS unique ids.
"""

import random
from datetime import date, timedelta

TOTAL_ROWS = 500
DATA_SEED = 20261217
FIRST_DAY = date(2026, 11, 1)
DAYS_COVERED = 45
FEE_PERCENT = 2
TAX_PERCENT_ON_FEE = 18


def make_settlements(count: int = TOTAL_ROWS, seed: int = DATA_SEED) -> list[dict[str, object]]:
    """Build the settlement rows. Money is in paise (integers), like Razorpay."""
    rng = random.Random(seed)
    days = sorted(rng.randrange(DAYS_COVERED) for _ in range(count))
    rows: list[dict[str, object]] = []
    for number, day in enumerate(days, start=1):
        amount = rng.randint(50_000, 5_000_000)  # 500 to 50,000 rupees
        fee = amount * FEE_PERCENT // 100
        tax = fee * TAX_PERCENT_ON_FEE // 100
        rows.append(
            {
                "id": f"setl_{number:06d}",
                "settled_on": (FIRST_DAY + timedelta(days=day)).isoformat(),
                "amount": amount,
                "fee": fee,
                "tax": tax,
                "net": amount - fee - tax,
                "currency": "INR",
                "utr": f"CHB{rng.randrange(10**11, 10**12)}",
                "lane": "synthetic",
            }
        )
    return rows

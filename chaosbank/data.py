"""The rows ChaosBank serves. They come from the seed, so bank rows link to real payments.

The same seed always gives the same rows, so data loss can be measured:
a client that works perfectly sees exactly TOTAL_ROWS unique settlement ids.
Only settlements and payments are loaded here. The answer key never is.
"""

from seed.generate import TOTAL_SETTLEMENTS, build

TOTAL_ROWS = TOTAL_SETTLEMENTS  # 500


def make_settlements() -> list[dict[str, object]]:
    return build().settlements


def make_payments() -> list[dict[str, object]]:
    return build().payments

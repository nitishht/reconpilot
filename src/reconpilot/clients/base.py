def backoff_seconds(attempt: int) -> int:
    """Return how many seconds to wait after a failed attempt."""
    wait = 2 ** (attempt - 1)  # fill in the blank
    return min(wait, 30)
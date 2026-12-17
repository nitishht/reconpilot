"""Seeded fault picker.

Every request draws the same number of random values, in the same order,
whatever happens. So the same seed and the same requests always give the
same faults, and a run can be repeated exactly.
"""

import random
from dataclasses import dataclass

from pydantic import BaseModel, Field

MAX_DUPLICATE_ROWS = 5


class ChaosConfig(BaseModel):
    """Fault rates are chances from 0 to 1. Everything starts at 0 (no faults)."""

    rate_401: float = Field(0.0, ge=0, le=1, description="Token suddenly expires")
    rate_429: float = Field(0.0, ge=0, le=1, description="Too many requests")
    rate_500: float = Field(0.0, ge=0, le=1, description="Server error")
    rate_timeout: float = Field(0.0, ge=0, le=1, description="Answer very slowly")
    rate_duplicate: float = Field(0.0, ge=0, le=1, description="Repeat rows from the last page")
    retry_after_seconds: int = Field(1, ge=0, le=60)
    timeout_seconds: float = Field(10.0, ge=0, le=60)
    seed: int = 42


@dataclass(frozen=True)
class Decision:
    """What to do with one request."""

    error: str | None  # "401", "429", "500", "timeout" or None
    duplicate_rows: int  # rows from the previous page to repeat; 0 means none


class FaultPicker:
    def __init__(self, config: ChaosConfig | None = None) -> None:
        self.configure(config or ChaosConfig())

    def configure(self, config: ChaosConfig) -> None:
        """Set new rates and restart the random sequence from the seed."""
        self.config = config
        self._rng = random.Random(config.seed)

    def pick(self) -> Decision:
        c = self.config
        # Draw everything first, always in this order, so the sequence is stable.
        draws = [self._rng.random() for _ in range(5)]
        overlap = self._rng.randint(1, MAX_DUPLICATE_ROWS)

        error: str | None = None
        for name, rate, draw in [
            ("401", c.rate_401, draws[0]),
            ("429", c.rate_429, draws[1]),
            ("500", c.rate_500, draws[2]),
            ("timeout", c.rate_timeout, draws[3]),
        ]:
            if draw < rate:
                error = name
                break

        duplicate_rows = overlap if draws[4] < c.rate_duplicate else 0
        return Decision(error=error, duplicate_rows=duplicate_rows)

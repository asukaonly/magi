"""Resource ceilings for spillover work. Display limits never set the search scope."""
from __future__ import annotations

from dataclasses import dataclass, field
import time


@dataclass(frozen=True, slots=True)
class RetrievalBudget:
    """Bound fallback I/O and allocation independently of a requested time range."""

    max_read_bytes: int = 128 * 1024 * 1024
    max_batch_bytes: int = 8 * 1024 * 1024
    max_files: int = 4096
    max_records: int = 131_072
    fallback_seconds: float = 45.0
    encode_seconds: float = 15.0
    max_encodings: int = 128
    concurrent_scans: int = 2


DEFAULT_BUDGET = RetrievalBudget()


@dataclass(slots=True)
class ReadMeter:
    budget: RetrievalBudget = DEFAULT_BUDGET
    started: float = field(default_factory=time.monotonic)
    consumed: int = 0

    def charge(self, payload: object) -> None:
        if isinstance(payload, str):
            self.consumed += len(payload.encode("utf-8"))

    def exhausted(self) -> bool:
        return (self.consumed >= self.budget.max_read_bytes
                or time.monotonic() - self.started >= self.budget.fallback_seconds)

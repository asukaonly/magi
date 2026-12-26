"""The event owner's filter contract for scoped ranking and final hydration."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from magi_plugin_sdk.storage_models.event_search import EventSearchScope as EventSearchScope

from ..core.persistence_errors import PersistenceUnavailableError

LexicalAuthorization = Callable[[list[str]], Awaitable[set[str]]]


class LexicalWindowIncomplete(PersistenceUnavailableError):
    """A scoped lexical read stopped before it could certify the requested window."""

    def __init__(self, reason: str, hits: list[tuple[str, float]]) -> None:
        super().__init__(reason)
        self.reason = reason
        self.hits = hits


@dataclass(slots=True)
class SearchCoverage:
    """Content-free reasons for incomplete reads across concurrent L1 paths."""

    lexical: set[str] = field(default_factory=set)
    vector: set[str] = field(default_factory=set)


_coverage: ContextVar[SearchCoverage | None] = ContextVar("event_search_coverage", default=None)


@contextmanager
def capture_search_coverage() -> Iterator[SearchCoverage]:
    """Use a fresh accumulator for each search, including nested calls."""
    result = SearchCoverage()
    token = _coverage.set(result)
    try:
        yield result
    finally:
        _coverage.reset(token)


def record_lexical_gap(reason: str) -> None:
    if coverage := _coverage.get():
        coverage.lexical.add(reason)


def record_vector_gap(reason: str) -> None:
    if coverage := _coverage.get():
        coverage.vector.add(reason)

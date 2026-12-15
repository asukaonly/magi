"""The event owner's filter contract for scoped ranking and final hydration."""

from collections.abc import Awaitable, Callable

from magi_plugin_sdk.storage_models.event_search import EventSearchScope as EventSearchScope

from ..core.persistence_errors import PersistenceUnavailableError

LexicalAuthorization = Callable[[list[str]], Awaitable[set[str]]]


class LexicalWindowIncomplete(PersistenceUnavailableError):
    """A scoped lexical read stopped before it could certify the requested window."""

    def __init__(self, reason: str, hits: list[tuple[str, float]]) -> None:
        super().__init__(reason)
        self.reason = reason
        self.hits = hits

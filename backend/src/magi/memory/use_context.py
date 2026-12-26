"""Host-owned authority for private memory. Never deserialize this from a message or a tool."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
import json
from typing import Any, Literal

from ..config import get_config

Purpose = Literal["chat", "lookup", "portrait", "reflection", "thread"]
OWNER_PRIVATE = "owner_private"


def _revision(agent: Any) -> str:
    # Retain no configuration text or secrets in the cache namespace.
    values = (
        agent.memory.privacy_filter.model_dump(mode="json"),
        sorted(agent.memory.owner_channel_refs),
        agent.personality.enable_state_memory,
    )
    return sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class UseContext:
    """An authenticated actor, one audience, one purpose and one revocable policy snapshot."""

    owner_id: str
    sender_ref: str
    persona_id: str | None
    purpose: Purpose
    visibility_scope: str
    policy_revision: str
    audience: str
    explicit_lookup: bool
    _agent: Any = field(repr=False, compare=False)
    _verify_delivery: Callable[[], Awaitable[bool]] | None = field(repr=False, compare=False)

    @classmethod
    def capture(
        cls, *, owner_id: str, sender_ref: str, persona_id: str | None, purpose: Purpose,
        visibility_scope: str, audience: str = "local", explicit_lookup: bool = False,
        verify_delivery: Callable[[], Awaitable[bool]] | None = None,
    ) -> UseContext:
        """Capture after the host has resolved the actual sender and the delivery plan."""
        agent = get_config().agent
        return cls(
            owner_id, sender_ref, persona_id, purpose, visibility_scope, _revision(agent), audience,
            explicit_lookup, agent, verify_delivery,
        )

    @property
    def cache_partition(self) -> str:
        parts = (self.owner_id, self.sender_ref, self.persona_id, self.purpose, self.visibility_scope,
                 self.audience, self.explicit_lookup, self.policy_revision)
        return sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()

    def permits_private(self, user_id: str | None, persona_id: str | None = None) -> bool:
        """Check partition and purpose before reading any private store or cache."""
        return bool(
            self.owner_id and self.sender_ref == self.owner_id == user_id
            and self.visibility_scope == OWNER_PRIVATE and self.purpose != "thread"
            and (not self.persona_id or not persona_id or self.persona_id == persona_id)
            and self.current()
        )

    def current(self) -> bool:
        agent = get_config().agent
        # A reload invalidates an in-flight use even if a grant was removed and re-added.
        return agent is self._agent and _revision(agent) == self.policy_revision

    def allows_event(self, event: Mapping[str, Any]) -> bool:
        return self.permits_private(event.get("user_id")) and private_original(event, self.owner_id)

    async def recheck(self) -> None:
        """Re-verify the audience after asynchronous work and before any provider call."""
        if (not self.current() or (self._verify_delivery and not await self._verify_delivery())
                or not self.current()):
            raise RuntimeError("Memory authorization changed before dispatch")


_current: ContextVar[UseContext | None] = ContextVar("memory_use", default=None)


def private_original(event: Mapping[str, Any], owner: str | None) -> bool:
    """A declared restriction can narrow the original row, never restore it."""
    for layer in (event, event.get("metadata_json"), event.get("metadata")):
        if not isinstance(layer, Mapping):
            continue
        if (layer.get("visibility_scope", OWNER_PRIVATE) != OWNER_PRIVATE
                or layer.get("memory_owner_user_id", owner) != owner
                or layer.get("owner_id", owner) != owner):
            return False
    return True


def current_use() -> UseContext | None:
    """Return task-local authority inherited by tools and parallel retrieval jobs."""
    return _current.get()


@contextmanager
def bind_use(use: UseContext) -> Iterator[UseContext]:
    """Do not let a nested operation change the actor or widen its audience."""
    parent = current_use()
    if parent and (parent.owner_id != use.owner_id or parent.sender_ref != use.sender_ref
                   or parent.visibility_scope != use.visibility_scope or parent.audience != use.audience
                   or parent.purpose != use.purpose or parent.explicit_lookup != use.explicit_lookup
                   or parent._verify_delivery is not use._verify_delivery or not use.current()
                   or (parent.persona_id and parent.persona_id != use.persona_id) or not parent.current()):
        raise PermissionError("Nested memory authority cannot change the active scope")
    token = _current.set(use)
    try:
        yield use
    finally:
        _current.reset(token)

"""Host-owned authority for private memory. Never deserialize this from a message or a tool."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
from typing import Any, Literal

from ..config import get_config
from ..config.memory_models import ExternalMemoryUse
from ..core.record_selection import RecordAccess
from .source_read_governance import ReadDependencies
from ..events.events import EventTypes

Participation = Literal["current_persona", "archive_only"]
ChatReceipt = Callable[[dict[str, Any], str | None], Awaitable[Participation | None]]
Purpose = Literal["chat", "lookup", "portrait", "reflection", "thread"]
OWNER_PRIVATE = "owner_private"


def _revision(agent: Any) -> str:
    # Retain no configuration text or secrets in the cache namespace.
    values = (
        agent.memory.privacy_filter.model_dump(mode="json"),
        agent.memory.external_memory_use,
        agent.memory.l4.enabled,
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
    external_memory_use: ExternalMemoryUse
    _agent: Any = field(repr=False, compare=False)
    _verify_delivery: Callable[[], Awaitable[bool]] | None = field(repr=False, compare=False)
    chat_receipt: ChatReceipt | None = field(default=None, repr=False, compare=False)
    chat_only: bool = False
    records: RecordAccess | None = None
    offered_sources: dict[str, str] = field(default_factory=dict, repr=False, compare=False)
    evidence: ReadDependencies = field(default_factory=ReadDependencies, repr=False, compare=False)

    @classmethod
    def capture(
        cls, *, owner_id: str, sender_ref: str, persona_id: str | None, purpose: Purpose,
        visibility_scope: str, audience: str = "local", explicit_lookup: bool = False,
        verify_delivery: Callable[[], Awaitable[bool]] | None = None,
        chat_receipt: ChatReceipt | None = None, chat_only: bool = False,
        records: RecordAccess | None = None,
    ) -> UseContext:
        """Capture after the host has resolved the actual sender and the delivery plan."""
        agent = get_config().agent
        return cls(
            owner_id, sender_ref, persona_id, purpose, visibility_scope, _revision(agent), audience,
            explicit_lookup, agent.memory.external_memory_use, agent, verify_delivery, chat_receipt, chat_only, records,
        )

    @property
    def cache_partition(self) -> str:
        parts = (self.owner_id, self.sender_ref, self.persona_id, self.purpose, self.visibility_scope,
                 self.audience, self.explicit_lookup, self.chat_only, self.chat_receipt is not None,
                 self.policy_revision, self.records.partition if self.records else None)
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

    @property
    def state_enabled(self) -> bool:
        """The archive may remain queryable with relationship memory disabled."""
        return bool(self.current() and self._agent.personality.enable_state_memory)

    @property
    def procedures_enabled(self) -> bool:
        return bool(self.current() and self._agent.memory.l4.enabled)

    @property
    def allows_external(self) -> bool:
        """Explicit authority belongs only to the lookup, never to the rest of that turn."""
        if self.chat_only:
            return False
        if self.records:
            return self.purpose == "lookup" and bool(self.records.targets)
        return self.purpose == "lookup" or (
            self.purpose in {"chat", "portrait"} and self.external_memory_use == "chat_association"
        )

    def allows_event(self, event: Mapping[str, Any]) -> bool:
        if not self.permits_private(event.get("user_id")) or not private_original(event, self.owner_id):
            return False
        chat = native_chat(event)
        if not chat and not self.allows_external:
            return False
        if self.records is None:
            return True
        from .privacy_filter import parse_event_metadata

        metadata = parse_event_metadata(event.get("metadata_json") or event.get("metadata"))
        return self.records.allows(chat=chat, metadata=metadata, timestamp=event.get("timestamp"))

    async def recheck(self) -> None:
        """Re-verify the audience after asynchronous work and before any provider call."""
        if not self.current():
            raise RuntimeError("Memory authorization changed before dispatch")
        await self.evidence.recheck()
        if (self._verify_delivery and not await self._verify_delivery()) or not self.current():
            raise RuntimeError("Memory authorization changed before dispatch")


_current: ContextVar[UseContext | None] = ContextVar("memory_use", default=None)


def native_chat(event: Mapping[str, Any]) -> bool:
    metadata = event.get("metadata_json") or event.get("metadata") or {}
    # The event translator stores a native AIResponse in external_activity.
    # Its message receipt and origin distinguish it from an imported assistant.
    reply = (event.get("author_type") == "assistant" and event.get("event_type") == EventTypes.AI_RESPONSE
             and bool(event.get("source_item_id"))
             and event.get("source_item_id") == event.get("idempotency_key"))
    return (
        event.get("source") == "chat" and (event.get("memory_domain") != "external_activity" or reply)
        and isinstance(metadata, Mapping) and "history_import" not in metadata
        and "source_connection_id" not in metadata
    )


def private_original(event: Mapping[str, Any], owner: str | None) -> bool:
    """A declared restriction can narrow the original row, never restore it."""
    from .privacy_filter import parse_event_metadata

    for layer in (event, parse_event_metadata(event.get("metadata_json")), parse_event_metadata(event.get("metadata"))):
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


def requires_live_memory() -> bool:
    """Identify new working material that depends on a non-replayable read."""
    use = current_use()
    return bool(use and use.evidence.bound)


@contextmanager
def bind_use(use: UseContext) -> Iterator[UseContext]:
    """Do not let a nested operation change the actor or widen its audience."""
    parent = current_use()
    if parent and (parent.owner_id != use.owner_id or parent.sender_ref != use.sender_ref
                   or parent.visibility_scope != use.visibility_scope or parent.audience != use.audience
                   or parent.external_memory_use != use.external_memory_use
                   or parent.purpose != use.purpose or parent.explicit_lookup != use.explicit_lookup
                   or parent._verify_delivery is not use._verify_delivery or not use.current()
                   or parent.evidence is not use.evidence
                   or parent.records != use.records or parent.chat_only != use.chat_only
                   or parent.chat_receipt is not use.chat_receipt
                   or (parent.persona_id and parent.persona_id != use.persona_id) or not parent.current()):
        raise PermissionError("Nested memory authority cannot change the active scope")
    token = _current.set(use)
    try:
        yield use
    finally:
        _current.reset(token)


@asynccontextmanager
async def model_lookup(user_id: str | None) -> AsyncIterator[UseContext]:
    """Only the root user's explicit request can broaden a model tool's purpose."""
    parent = current_use()
    if not parent or not parent.permits_private(user_id) or parent.purpose not in {"chat", "lookup"}:
        raise PermissionError("Memory tools require an authenticated owner turn")
    use = replace(parent, purpose="lookup") if parent.explicit_lookup else parent
    await use.recheck()
    token = _current.set(use)
    try:
        yield use
        await use.recheck()
    finally:
        _current.reset(token)

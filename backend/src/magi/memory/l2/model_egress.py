"""Keep evidence preparation and JSON transport bound to one scenario recipient."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any

from ...config import get_config
from ...llm import LLMProviderBridge, LLMScenario
from ..model_egress import MemoryModelEgress
from ..privacy_filter import parse_event_metadata
from .models import L2BatchEvent, L2EventWindow, L2HistoryContext
from .projection.errors import ProjectionInputsChangedError


@dataclass(frozen=True, slots=True)
class RecipientSnapshot:
    """Bind preparation to the original endpoint and a copy of the privacy rules."""

    endpoint: str = field(repr=False)
    policy: MemoryModelEgress
    _agent: object = field(repr=False)

    @classmethod
    def capture(cls, adapter: object | None) -> RecipientSnapshot:
        agent = get_config().agent if adapter is not None else None
        policy = MemoryModelEgress.for_adapter(adapter)
        return cls(
            str(getattr(adapter, "base_url", "")),
            replace(policy, settings=policy.settings.model_copy(deep=True)),
            agent,
        )

    def check(self, expected: object, current: object | None) -> None:
        if current is not expected or str(getattr(current, "base_url", "")) != self.endpoint:
            raise ProjectionInputsChangedError("The prepared projection recipient changed")
        # A revoke/regrant reload invalidates work even when the final settings match.
        if get_config().agent is not self._agent or MemoryModelEgress.for_adapter(current) != self.policy:
            raise ProjectionInputsChangedError("The projection privacy policy changed")


@dataclass(frozen=True, slots=True)
class L2ModelRecipient:
    service: object
    scenario: LLMScenario
    target: tuple[Any, LLMProviderBridge] | None
    snapshot: RecipientSnapshot

    @property
    def policy(self) -> MemoryModelEgress:
        return self.snapshot.policy


_bound_recipient: ContextVar[L2ModelRecipient | None] = ContextVar("l2_model_recipient", default=None)


def bound_recipient(service: object) -> L2ModelRecipient | None:
    current = _bound_recipient.get()
    return current if current is not None and current.service is service else None


@contextmanager
def bind_recipient(
    service: object, *, scenario: LLMScenario = LLMScenario.AUXILIARY,
) -> Iterator[MemoryModelEgress]:
    from .llm_json_client import L2LLMJsonClientMixin

    current = bound_recipient(service)
    if current is not None:
        if current.scenario != scenario:
            raise ProjectionInputsChangedError("Cannot reinterpret prepared evidence for another scenario")
        yield current.policy
        return
    target = service._get_llm_target(scenario=scenario) if isinstance(service, L2LLMJsonClientMixin) else None
    snapshot = RecipientSnapshot.capture(target[0] if target else None)
    token = _bound_recipient.set(L2ModelRecipient(service, scenario, target, snapshot))
    try:
        yield snapshot.policy
    finally:
        _bound_recipient.reset(token)


def extraction_policy() -> MemoryModelEgress:
    current = _bound_recipient.get()
    return current.policy if current else MemoryModelEgress.for_adapter(None)


def review_source_metadata(policy: MemoryModelEgress, record: dict[str, Any]) -> dict[str, Any]:
    """Retain a local source's eligibility when the optional reviewer is remote."""
    metadata: dict[str, Any] = parse_event_metadata(record.get("metadata_json"))
    if policy.is_local and replace(policy, is_local=False).prepare_record(record) != record:
        return {**metadata, "exclude_from_llm": True}
    return metadata


def prepare_window(window: L2EventWindow, policy: MemoryModelEgress) -> L2EventWindow:
    if policy.is_local:
        return window
    events = [
        L2BatchEvent.from_dict({**record, "event_id": event.event_id})
        for event in window.events
        if (record := policy.prepare_record(event.to_dict())) is not None
    ]
    history = [
        L2HistoryContext.from_dict({**record, "event_id": context.event_id})
        for context in window.history_contexts
        if (record := policy.prepare_record(context.to_dict())) is not None
    ]
    return L2EventWindow(
        events=events, history_contexts=history,
        summary=replace(window.summary, event_count=len(events), history_context_count=len(history)),
    )

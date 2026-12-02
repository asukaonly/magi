"""Keep evidence preparation and every step of one summary on the same recipient."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json
from typing import Any

from ...llm import LLMProviderBridge
from ..model_egress import MemoryModelEgress

# A letter-only digest cannot be mistaken for an identity or payment number.
_DIGIT_TO_LETTER = str.maketrans("0123456789", "ghijklmnop")


def prepare_derived_record(
    policy: MemoryModelEgress,
    record: dict[str, Any],
) -> dict[str, Any] | None:
    """Also govern free text inside plugin fields, tags and inherited summaries."""
    prepared = policy.prepare_record(record)
    if prepared is None:
        return None
    checked = policy.prepare_text(json.dumps(prepared, ensure_ascii=False))
    if checked is None:
        return None
    try:
        return json.loads(checked)
    except ValueError:
        return None


class SummaryCloudEvidence:
    """Prepare source rows and keep masked wire identifiers separate from storage keys."""

    def __init__(self, policy: MemoryModelEgress) -> None:
        self.policy = policy
        self._original_ids: dict[str, str] = {}

    def prepare_record(self, event: dict[str, Any]) -> dict[str, Any] | None:
        record = self.policy.prepare_record(event)
        if record is not None and record.get("event_id") != event.get("event_id"):
            original = str(event["event_id"])
            alias = "source-" + sha256(original.encode()).hexdigest().translate(_DIGIT_TO_LETTER)
            record["event_id"] = alias
            self._original_ids[alias] = original
        return record

    def rows(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [row for event in events if (row := self.prepare_record(event)) is not None]

    def source_ids(self, ids: list[str]) -> list[str]:
        return [self._original_ids.get(value, value) for value in ids]


class SummaryModelRecipient:
    def __init__(self, resolve_adapter: Callable[[], Any]) -> None:
        self._resolve_adapter = resolve_adapter
        self._bound: ContextVar[tuple[Any, LLMProviderBridge] | None] = ContextVar("l3_target")

    def target(self) -> tuple[Any, LLMProviderBridge] | None:
        try:
            return self._bound.get()
        except LookupError:
            adapter = self._resolve_adapter()
            return (adapter, LLMProviderBridge(adapter)) if adapter is not None else None

    @contextmanager
    def bind(self, *, enabled: bool) -> Iterator[SummaryCloudEvidence | None]:
        target = self.target() if enabled else None
        token = self._bound.set(target)
        try:
            policy = MemoryModelEgress.for_adapter(target[0]) if target else None
            yield (
                SummaryCloudEvidence(policy) if policy is not None and not policy.is_local else None
            )
        finally:
            self._bound.reset(token)

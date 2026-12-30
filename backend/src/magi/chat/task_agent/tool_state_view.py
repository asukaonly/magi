"""Bounded session-local prompt projection. Runtime traces own execution evidence."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from itertools import islice
from typing import TYPE_CHECKING, Any

from magi.memory.use_context import requires_live_memory

if TYPE_CHECKING:
    from magi.agent.execution.function_calling.types import ToolObservation

HistoryKey = tuple[str, str]

_HANDLE_FIELDS = (
    "attachment_id",
    "asset_ref_id",
    "event_id",
    "entity_id",
    "task_id",
    "worker_id",
    "source_item_id",
    "message_id",
)
_MAX_RECORDS_PER_SESSION = 100
_MAX_FIELD_CHARS = 160


def _preview(value: object) -> str:
    return value.strip()[:_MAX_FIELD_CHARS] if isinstance(value, str) else ""


def _summary(data: dict[str, Any]) -> str:
    if summary := _preview(data.get("summary")):
        return summary
    recall = data.get("recall")
    if isinstance(recall, dict):
        if summary := _preview(recall.get("summary")):
            return summary
        if status := _preview(recall.get("status")):
            return _preview(f"historical_recall status={status}")
    count = data.get("resolved_count")
    if type(count) is int and 0 <= count <= 2**63 - 1:
        return f"Resolved {count} asset(s)."
    attachments = data.get("chat_attachments")
    if isinstance(attachments, list):
        return f"Prepared {len(attachments)} chat attachment(s)."
    references = data.get("asset_refs")
    if isinstance(references, list):
        return f"Returned {len(references)} asset ref(s)."
    return ""


def _handles(data: dict[str, Any]) -> tuple[str, ...]:
    """Copy distinct short identifiers without truncating or serializing containers."""
    handles: list[str] = []

    def visit(value: Any, depth: int) -> None:
        if depth > 3 or len(handles) == 6:
            return
        if isinstance(value, dict):
            for field in _HANDLE_FIELDS:
                candidate = value.get(field)
                if type(candidate) is int and candidate.bit_length() <= 64:
                    candidate = str(candidate)
                if not isinstance(candidate, str) or not 0 < len(candidate.strip()) <= _MAX_FIELD_CHARS:
                    continue
                handle = f"{field}:{candidate.strip()}"
                if handle not in handles:
                    handles.append(handle)
                    if len(handles) == 6:
                        return
            if depth < 3:
                for nested in value.values():
                    visit(nested, depth + 1)
                    if len(handles) == 6:
                        return
        elif isinstance(value, list):
            for item in value[:3]:
                visit(item, depth + 1)

    visit(data, 0)
    return tuple(handles)


@dataclass(frozen=True, slots=True)
class _ToolState:
    tool_name: str
    success: bool
    turn_id: str | None
    execution_time_ms: int
    outcome: str = ""
    handles: tuple[str, ...] = ()
    error_code: str = ""
    error_message: str = ""
    config_path: str | None = None
    next_action: str | None = None

    @classmethod
    def from_observation(cls, observation: ToolObservation) -> _ToolState:
        identity = (observation.tool_name, observation.success, observation.turn_id, observation.execution_time_ms)
        if requires_live_memory():
            return cls(*identity)
        data = observation.data
        outcome, handles = _summary(data), _handles(data)
        if observation.success:
            return cls(*identity, outcome=outcome, handles=handles)
        return cls(
            *identity,
            outcome=outcome,
            handles=handles,
            error_code=_preview(observation.error_code),
            error_message=_preview(observation.error),
            config_path=_preview(data.get("config_path")) or None,
            next_action=_preview(data.get("next_action")) or None,
        )

    def state(self) -> dict[str, Any]:
        row: dict[str, Any] = {
            "tool_name": self.tool_name,
            "status": "success" if self.success else "error",
            "execution_time_ms": self.execution_time_ms,
        }
        if self.turn_id:
            row["turn_id"] = self.turn_id
        if self.outcome:
            row["outcome"] = self.outcome
        if self.error_code:
            row["error_code"] = self.error_code
        if self.error_message:
            row["error_message"] = self.error_message
        if self.handles:
            row["handles"] = list(self.handles)
        return row


class ChatToolStateView:
    """Project at observation time, while the turn's memory-use scope is active."""

    def __init__(self) -> None:
        self._records: dict[HistoryKey, deque[_ToolState]] = {}

    def record(self, observation: ToolObservation) -> None:
        key = observation.user_id, observation.session_id
        records = self._records.setdefault(key, deque(maxlen=_MAX_RECORDS_PER_SESSION))
        records.append(_ToolState.from_observation(observation))

    def evict(self, history_key: HistoryKey) -> None:
        self._records.pop(history_key, None)

    def recent_errors(self, history_key: HistoryKey, limit: int = 3) -> list[dict[str, Any]]:
        errors: list[dict[str, Any]] = []
        for item in reversed(self._records.get(history_key, ())):
            if item.success:
                continue
            errors.append({
                "tool_name": item.tool_name,
                "error_code": item.error_code or "UNKNOWN",
                "error_message": item.error_message,
                "config_path": item.config_path,
                "next_action": item.next_action,
            })
            if len(errors) >= limit:
                break
        return errors

    def recent_state(self, history_key: HistoryKey, limit: int = 4) -> list[dict[str, Any]]:
        records = self._records.get(history_key, ())
        return [item.state() for item in islice(reversed(records), limit)]

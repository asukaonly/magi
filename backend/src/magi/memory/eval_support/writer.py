"""Benchmark-facing writer that replays normalized records into memory."""

from __future__ import annotations

import math
from typing import Any

from ...events.domain_payloads import TaskContext
from ...events.events import Event, EventTypes
from ..event_contracts import MemoryEvent, project_memory_event
from ..reply_feedback import chat_feedback_metadata
from .contracts import EvalMemoryWriteRecord
from .namespace import is_eval_namespace


EVAL_EXTERNAL_OBSERVATION_EVENT_TYPE = "BenchmarkExternalObservation"


class InvalidReplay(ValueError):
    """A replay must be well formed and belong to a single benchmark question."""


class EvalMemoryWriter:
    """Write benchmark replay records through the unified memory ingest path."""

    def __init__(self, unified_memory: Any) -> None:
        self._memory = unified_memory

    async def write_records(
        self, *, namespace: str, records: list[EvalMemoryWriteRecord],
    ) -> list[dict[str, Any]]:
        """Admit every record before the first write, then persist in observation order."""
        if not is_eval_namespace(namespace):
            raise InvalidReplay("Expected a benchmark question namespace")
        events = [self._project(namespace, record) for record in records]
        return [
            await self._memory.ingest_event(event)
            for event in sorted(events, key=lambda event: event.timestamp)
        ]

    def _project(self, namespace: str, record: EvalMemoryWriteRecord) -> MemoryEvent:
        if record.namespace != namespace:
            raise InvalidReplay("Replay record belongs to a different namespace")
        if not record.session_id.strip() or not math.isfinite(record.timestamp):
            raise InvalidReplay("Replay requires a session and a finite timestamp")
        event_type, author_type = self._resolve_role_mapping(record.role)
        occurrence = Event(
            type=event_type,
            data=record,
            timestamp=record.timestamp,
            source="benchmark.eval_support" if author_type == "external" else "chat",
            correlation_id=record.turn_id or f"{record.session_id}:{record.timestamp}",
        )
        context = TaskContext(
            session_id=record.session_id, turn_id=record.turn_id, task_id=None, user_id=record.namespace,
        )
        return project_memory_event(
            occurrence, context, event_type=event_type, content=record.content,
            author_type=author_type, content_type="text",
            metadata_json=chat_feedback_metadata({"content": record.content}) if author_type == "user" else None,
        )

    @staticmethod
    def _resolve_role_mapping(role: str) -> tuple[str, str]:
        normalized = str(role).strip().lower()
        if normalized == "user":
            return EventTypes.USER_MESSAGE, "user"
        if normalized == "assistant":
            return EventTypes.AI_RESPONSE, "assistant"
        if normalized == "external":
            return EVAL_EXTERNAL_OBSERVATION_EVENT_TYPE, "external"
        raise InvalidReplay("Unsupported benchmark replay role")

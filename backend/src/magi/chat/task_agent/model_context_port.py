"""Chat-owned adapter for the generic model-context runtime port."""

from __future__ import annotations

from collections import Counter, defaultdict
import json
from typing import Any, Mapping
from uuid import uuid4

from magi.chat.model_context import (
    ModelContextItem,
    ModelContextItemKind,
    ModelContextScope,
    ModelContextRunClosedError as ChatModelContextRunClosedError,
    infer_model_context_item_kind,
)
from magi.agent.execution.model_context_port import ModelContextRunClosedError
from magi.chat.ports import ChatRepository
from magi.core.logger import get_logger
from magi.memory.use_context import requires_live_memory
from magi.utils.message_images import with_image_references
from magi.utils.model_context_messages import (
    runtime_message_provenance,
    set_runtime_message_provenance,
    strip_runtime_context_metadata,
    strip_runtime_message_provenance,
)
from magi.utils.tool_result_metadata import strip_tool_result_metadata, tool_result_metadata

logger = get_logger(__name__)


class ChatModelContextPort:
    """Translate runtime messages into the chat-owned canonical context log."""

    def __init__(
        self,
        *,
        store: ChatRepository,
        session_id: str,
        revision: int,
        persona_id: str | None = None,
    ) -> None:
        self._store = store
        self._session_id = str(session_id or "").strip()
        self._revision = int(revision)
        self._persona_id = str(persona_id or "").strip() or None
        self._run_id: str | None = None
        self._items: tuple[ModelContextItem, ...] | None = None
        if not self._session_id:
            raise ValueError("Session ID is required for chat model context")

    @property
    def revision(self) -> int:
        return self._revision

    async def commit(
        self,
        *,
        messages: list[dict[str, Any]],
        turn_id: str | None,
        run_id: str,
        step_index: int,
        system_prompt: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        boundary_kind: str | None = None,
        request_options: Mapping[str, Any] | None = None,
    ) -> None:
        if self._run_id != run_id or self._items is None:
            current = await self._store.load_model_context(
                session_id=self._session_id,
                run_id=run_id,
            )
            self._run_id = run_id
            self._revision = current.revision
            self._items = current.items
        items = _align_runtime_items(
            current=self._items,
            messages=messages,
            turn_id=turn_id,
            persona_id=self._persona_id,
        )
        previous_revision = self._revision
        boundary_id: str | None = None
        epoch_id: str | None = None
        try:
            if boundary_kind is not None:
                if system_prompt is None or tools is None:
                    raise ValueError("Model boundary requires system prompt and tools")
                snapshot, boundary = await self._store.prepare_model_context_call(
                    session_id=self._session_id,
                    items=items,
                    expected_revision=previous_revision,
                    system_prompt=system_prompt,
                    tools=tools,
                    boundary_kind=boundary_kind,
                    turn_id=turn_id,
                    run_id=run_id,
                    step_index=step_index,
                    request_options=request_options,
                )
                boundary_id = boundary.boundary_id
                epoch_id = boundary.epoch_id
            else:
                snapshot = await self._store.sync_model_context_surface(
                    session_id=self._session_id,
                    items=items,
                    expected_revision=previous_revision,
                    turn_id=turn_id,
                    run_id=run_id,
                    step_index=step_index,
                )
        except ChatModelContextRunClosedError as exc:
            raise ModelContextRunClosedError(str(exc)) from exc
        self._revision = snapshot.revision
        self._items = snapshot.items
        logger.info(
            "agent_run.model_context_committed",
            session_id=self._session_id,
            run_id=run_id,
            turn_id=turn_id,
            step_index=step_index,
            previous_revision=previous_revision,
            revision=self._revision,
            item_count=len(items),
            changed=self._revision != previous_revision,
            boundary_kind=boundary_kind,
            boundary_id=boundary_id,
            epoch_id=epoch_id,
            accepted_revision=snapshot.accepted_revision,
        )


def _item_from_runtime_message(
    message: dict[str, Any],
    *,
    turn_id: str | None,
    persona_id: str | None,
    context_item_id: str,
) -> ModelContextItem:
    normalized_message = _normalize_message_for_storage(message)
    kind = infer_model_context_item_kind(normalized_message)
    source, scope = _CONTEXT_ORIGINS[kind]
    provenance = runtime_message_provenance(message)
    metadata: dict[str, Any] = {"context_item_id": context_item_id}
    if kind not in {ModelContextItemKind.USER_MESSAGE, ModelContextItemKind.RUNTIME_WORLD_STATE} and requires_live_memory():
        # Tool arguments, subsequent observations and compactions can all echo a private input.
        metadata["requires_live_memory"] = True
    tool_result = tool_result_metadata(message)
    if tool_result is not None:
        metadata["tool_result"] = tool_result.to_dict()
    origin_turn_id = provenance.get("origin_turn_id") or str(turn_id or "").strip()
    resolved_persona_id = provenance.get("persona_id") or str(persona_id or "").strip()
    if origin_turn_id:
        metadata["origin_turn_id"] = origin_turn_id
    if resolved_persona_id:
        metadata["persona_id"] = resolved_persona_id
    return ModelContextItem.from_prompt_message(
        normalized_message,
        source=source,
        kind=kind,
        scope=scope,
        metadata=metadata,
    )


def _align_runtime_items(
    *,
    current: tuple[ModelContextItem, ...],
    messages: list[dict[str, Any]],
    turn_id: str | None,
    persona_id: str | None,
) -> tuple[ModelContextItem, ...]:
    current_by_id = {
        context_item_id: item
        for item in current
        if (context_item_id := str(item.metadata.get("context_item_id") or "").strip())
    }
    current_by_key: dict[str, list[ModelContextItem]] = defaultdict(list)
    for item in current:
        current_by_key[_message_key(item.message, item.kind)].append(item)
    normalized = [_normalize_message_for_storage(message) for message in messages]
    desired_key_counts = Counter(_message_key(message) for message in normalized)
    aligned: list[ModelContextItem] = []
    for runtime_message, normalized_message in zip(messages, normalized, strict=True):
        provenance = runtime_message_provenance(runtime_message)
        context_item_id = provenance.get("context_item_id")
        reused = current_by_id.get(context_item_id or "")
        key = _message_key(normalized_message)
        if reused is None and not context_item_id:
            candidates = current_by_key.get(key, [])
            if len(candidates) == 1 and desired_key_counts[key] == 1:
                reused = candidates[0]
                context_item_id = str(
                    reused.metadata.get("context_item_id") or ""
                ).strip() or None
        tool_result = tool_result_metadata(runtime_message)
        result_metadata = tool_result.to_dict() if tool_result is not None else None
        if (
            reused is not None
            and _message_key(reused.message, reused.kind) == key
            and reused.metadata.get("tool_result") == result_metadata
        ):
            set_runtime_message_provenance(
                runtime_message,
                context_item_id=context_item_id,
                origin_turn_id=str(reused.metadata.get("origin_turn_id") or "").strip() or None,
                persona_id=str(reused.metadata.get("persona_id") or "").strip() or None,
            )
            aligned.append(reused)
            continue
        context_item_id = context_item_id or uuid4().hex
        set_runtime_message_provenance(
            runtime_message,
            context_item_id=context_item_id,
            origin_turn_id=provenance.get("origin_turn_id") or str(turn_id or "").strip() or None,
            persona_id=provenance.get("persona_id") or str(persona_id or "").strip() or None,
        )
        aligned.append(
            _item_from_runtime_message(
                runtime_message,
                turn_id=turn_id,
                persona_id=persona_id,
                context_item_id=context_item_id,
            )
        )
    return tuple(aligned)


def _message_key(message: Mapping[str, Any], kind: ModelContextItemKind | None = None) -> str:
    return json.dumps(
        [(kind or infer_model_context_item_kind(message)).value, strip_runtime_context_metadata(message)],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


_CONTEXT_ORIGINS = {
    ModelContextItemKind.RUNTIME_WORLD_STATE: ("runtime_world_state", ModelContextScope.SESSION),
    ModelContextItemKind.WORKING_CONTEXT: ("context_assembly", ModelContextScope.RUN),
    ModelContextItemKind.LAUNCH_CONTEXT: ("launch_context", ModelContextScope.RUN),
    ModelContextItemKind.RUNTIME_OBSERVATION: ("attachment_grounding", ModelContextScope.RUN),
    ModelContextItemKind.RUNTIME_CONTROL: ("runtime_control", ModelContextScope.RUN),
    ModelContextItemKind.COMPACTION_SUMMARY: ("context_compactor", ModelContextScope.SESSION),
    ModelContextItemKind.USER_MESSAGE: ("user", ModelContextScope.SESSION),
    ModelContextItemKind.ASSISTANT_MESSAGE: ("model", ModelContextScope.SESSION),
    ModelContextItemKind.ASSISTANT_TOOL_CALL: ("model", ModelContextScope.RUN),
    ModelContextItemKind.TOOL_RESULT: ("tool", ModelContextScope.RUN),
}


def _normalize_message_for_storage(message: dict[str, Any]) -> dict[str, Any]:
    """Remove attachment bytes while retaining stable model-visible handles."""

    normalized = strip_tool_result_metadata(strip_runtime_message_provenance(message))
    return with_image_references(normalized)


__all__ = ["ChatModelContextPort"]

"""Shared builders for runtime notification payload records."""

from __future__ import annotations

import json
import time
from typing import Any

from magi_plugin_sdk.delivery import DeliveryChunk, DeliveryContent
from magi.core.chat_read_models import ChatDisplayMessage, ChatSessionSummary
from magi.core.client_events import (
    ProductMessageHidden,
    ProductMessageUpsert,
    ProductResponseDisplay,
    ProductResponsePreview,
    ProductTurnControl,
    ProductTurnPresentation,
)

from .contracts import RuntimeNotificationRecord
from .timing import now_wall_ms


CHAT_MESSAGE_UPSERTED = "chat_message_upserted"
CHAT_MESSAGE_HIDDEN = "chat_message_hidden"
TURN_UX_PLAN = "turn_ux_plan"
TRACE_UPDATE = "trace_update"
EXECUTION_CONTROL = "execution_control"
CONTEXT_USAGE = "context_usage"
AGENT_RESPONSE = "agent_response"
AGENT_RESPONSE_CHUNK = "agent_response_chunk"


def build_notification_record(
    *,
    channel: str,
    user_id: str,
    session_id: str,
    payload: dict[str, Any],
    turn_id: str | None = None,
    created_at_ms: int = 0,
) -> RuntimeNotificationRecord:
    return RuntimeNotificationRecord(
        notification_id=0,
        channel=channel,
        user_id=str(user_id or ""),
        session_id=str(session_id or ""),
        turn_id=turn_id,
        payload_json=json.dumps(payload, ensure_ascii=False, default=str),
        created_at_ms=created_at_ms,
    )


def chat_message_upsert_payload(
    *,
    user_id: str,
    session_id: str,
    message_id: str,
    message: ChatDisplayMessage,
    session_summary: ChatSessionSummary | None,
) -> dict[str, Any]:
    return ProductMessageUpsert.model_validate({
        "user_id": user_id, "session_id": session_id, "message_id": message_id,
        "message": message.to_dict(), "session_summary": session_summary,
    }).model_dump(mode="json")


def chat_message_hidden_payload(
    *,
    user_id: str,
    session_id: str,
    message_id: str,
    session_summary: ChatSessionSummary | None,
) -> dict[str, Any]:
    return ProductMessageHidden(
        user_id=user_id, session_id=session_id, message_id=message_id, session_summary=session_summary,
    ).model_dump(mode="json")


def turn_ux_plan_payload(
    *,
    user_id: str,
    session_id: str,
    turn_id: str,
    ux_plan: dict[str, Any],
    timestamp_ms: int,
) -> dict[str, Any]:
    return ProductTurnPresentation(
        user_id=user_id, session_id=session_id, turn_id=turn_id,
        ux_plan=ux_plan, timestamp=timestamp_ms / 1000.0,
    ).model_dump(mode="json")


def trace_update_record(*, user_id: str, session_id: str, turn_id: str) -> RuntimeNotificationRecord:
    """Signal a scoped diagnostic refresh without copying trace contents."""
    return build_notification_record(
        channel=TRACE_UPDATE, user_id=user_id, session_id=session_id, turn_id=turn_id,
        payload={"user_id": user_id, "session_id": session_id, "turn_id": turn_id, "refresh_trace": True},
        created_at_ms=now_wall_ms(),
    )


def execution_control_payload(
    *,
    user_id: str,
    session_id: str,
    turn_id: str,
    run_id: str | None,
    state: str,
    can_cancel: bool,
    label: str | None,
) -> dict[str, Any]:
    return ProductTurnControl(
        user_id=user_id, session_id=session_id, turn_id=turn_id, run_id=run_id,
        state=state, can_cancel=can_cancel, label=label, timestamp=time.time(),
    ).model_dump(mode="json")


def context_usage_payload(
    *,
    user_id: str,
    session_id: str,
    turn_id: str,
    context_usage: dict[str, Any],
) -> dict[str, Any]:
    return {
        "user_id": user_id,
        "session_id": session_id,
        "turn_id": turn_id,
        "used_tokens": context_usage.get("used_tokens", 0),
        "window_size": context_usage.get(
            "context_window",
            context_usage.get("window_size", 0),
        ),
        "input_capacity": context_usage.get("input_capacity", 0),
        "threshold": context_usage.get(
            "compaction_threshold",
            context_usage.get("threshold", 0),
        ),
        "measurement": context_usage.get("measurement"),
        "model_provider": context_usage.get("model_provider"),
        "model_id": context_usage.get("model_id"),
        "updated_at_ms": context_usage.get("updated_at_ms"),
        "timestamp": time.time(),
    }


def agent_response_payload(*, user_id: str, session_id: str, reply: DeliveryContent) -> dict[str, Any]:
    """Project only public fields from an accepted host delivery."""
    return ProductResponseDisplay.model_validate({
        "user_id": user_id, "session_id": session_id, "turn_id": reply.turn_id,
        "content": reply.text, "is_final": True, "timestamp": time.time(),
        "message_id": reply.message_id, "message_kind": reply.message_kind,
        "attachments": list(reply.attachments), "persona_id": reply.persona_id,
        "message_payload": reply.message_payload, "ux_plan": reply.ux_plan, "trace_available": reply.trace_available,
    }).model_dump(mode="json", exclude_defaults=True)


def agent_response_chunk_payload(*, user_id: str, session_id: str, chunk: DeliveryChunk) -> dict[str, Any]:
    return ProductResponsePreview(
        user_id=user_id, session_id=session_id, turn_id=chunk.turn_id,
        event=chunk.event, is_final=chunk.event.kind == "done",
        seq=chunk.seq, timestamp=time.time(), persona_id=chunk.persona_id,
    ).model_dump(mode="json", exclude_none=True)


__all__ = [
    "AGENT_RESPONSE",
    "AGENT_RESPONSE_CHUNK",
    "CHAT_MESSAGE_HIDDEN",
    "CHAT_MESSAGE_UPSERTED",
    "CONTEXT_USAGE",
    "EXECUTION_CONTROL",
    "TRACE_UPDATE",
    "TURN_UX_PLAN",
    "agent_response_chunk_payload",
    "agent_response_payload",
    "build_notification_record",
    "chat_message_hidden_payload",
    "chat_message_upsert_payload",
    "context_usage_payload",
    "execution_control_payload",
    "trace_update_record",
    "turn_ux_plan_payload",
]

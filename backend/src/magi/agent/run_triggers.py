"""Build run provenance from native or external user-message sources.

Domain drivers carry the resulting trigger alongside their own request and
persistence contracts before constructing the engine's AgentRunRequest.
"""
from __future__ import annotations

from magi_plugin_sdk.run_trigger import RunTrigger
from magi_plugin_sdk.endpoints import EndpointRef, IngressContext

# Dispatcher ``source`` strings that count as "native magi chat" (HTTP /chat,
# chat UI). Anything else (telegram / weixin / slack / ...) is an external
# inbound channel.
MAGI_NATIVE_SOURCES = frozenset({"api", "magi-chat", "chat_sse"})


def is_external_source(source: str | None) -> bool:
    """Classify a dispatcher ``source`` string.

    Empty/whitespace counts as native (matches the legacy default in
    ``UserMessagePayload``). Case-insensitive so plugins using ``"Telegram"``
    still classify correctly.
    """
    normalized = (source or "api").strip().lower()
    if not normalized:
        return False
    return normalized not in MAGI_NATIVE_SOURCES


def build_user_message_trigger(
    *,
    source: str | None,
    requester: str,
    content: str | None,
    turn_id: str | None,
    ingress: IngressContext | None = None,
    delivery_targets: tuple[EndpointRef, ...] | None = None,
    isolated_record_scope: bool = False,
    fixed_reasoning: bool = False,
) -> RunTrigger:
    """Build a source-aware ``RunTrigger`` for a fresh user-message run.

    - native source (``MAGI_NATIVE_SOURCES``) → ``user_message`` with
      ``source_channel="chat_sse"``.
    - any other source → ``external_inbound`` with ``source_channel`` set to the
      (lowercased) dispatcher source so downstream consumers can reason about
      provenance.
    """
    correlation = [turn_id] if turn_id else []
    payload: dict[str, object] = {"content": content} if content else {}
    if isolated_record_scope:
        # This bit can only prevent merging. The grant stays on the authenticated turn.
        payload["isolated_record_scope"] = True
    if fixed_reasoning:
        payload["isolated_reasoning"] = True
    if delivery_targets is not None:
        payload["delivery_targets"] = [target.to_dict() for target in delivery_targets]
    if is_external_source(source):
        return RunTrigger(
            trigger_type="external_inbound",
            source_channel=(source or "").strip().lower(),
            requester=requester,
            priority="foreground",
            correlation=correlation,
            payload=payload,
            ingress=ingress,
        )
    return RunTrigger(
        trigger_type="user_message",
        source_channel="chat_sse",
        requester=requester,
        priority="foreground",
        correlation=correlation,
        payload=payload,
        ingress=ingress,
    )


__all__ = ["MAGI_NATIVE_SOURCES", "is_external_source", "build_user_message_trigger"]

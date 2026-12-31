from __future__ import annotations

from unittest.mock import Mock

import pytest

from magi.agent.task_agents.common import IncomingFactKind, UserMessagePayload
from magi.agent.execution.attachment_resolver import NullAttachmentResolver
from magi.agent.task_agents.handlers.attachment_context import resolve_effective_turn_attachments
from magi.agent.task_agents.handlers.contracts import ChatReplyContext, ChatRuntimeContext

_NULL_RESOLVER = NullAttachmentResolver()


def _context(*, attachments=None, **kwargs):
    payload = UserMessagePayload(
        user_id="user-1", session_id="session-1", content="describe", attachments=attachments or [],
    )
    return ChatRuntimeContext(
        user_id=payload.user_id, session_id=payload.session_id,
        agent_id="chat", agent_type="chat", runtime_key="chat:user-1",
        latest_fact=None, latest_payload=payload, latest_user_message=payload.content,
        recent_facts=[], batch_facts=[], history=[], conversation_history=[],
        incoming_fact_kind=IncomingFactKind.USER_MESSAGE, **kwargs,
    )


class _FakeReadService:
    def get_attachment_payload(
        self,
        user_id: str,
        session_id: str,
        attachment_id: str,
    ) -> dict[str, object] | None:
        assert user_id == "user-1"
        assert session_id == "session-1"
        assert attachment_id == "att-image"
        return {
            "attachment_id": "att-image",
            "turn_id": "turn-1",
            "kind": "image",
            "original_name": "image.png",
            "mime_type": "image/png",
            "storage_path": "/runtime/chat/image.png",
        }


def test_effective_turn_attachments_include_explicit_reply_target_attachments() -> None:
    context = _context(
        allow_media_grounding_for_conversation=True,
        core_model_supports_vision=True,
        reply_context=ChatReplyContext(
            message_id="msg-image",
            role="user",
            content_excerpt="这个是谁",
            is_explicit_reply=True,
            references_prior_turn=True,
            structured_payload={
                "attachments": [
                    {"attachment_id": "att-image", "kind": "image", "original_name": "image.png"}
                ]
            },
        ),
    )

    assert resolve_effective_turn_attachments(context, resolver=_NULL_RESOLVER) == [
        {"attachment_id": "att-image", "kind": "image", "original_name": "image.png"}
    ]


def test_effective_turn_attachments_ignore_non_explicit_reply_context() -> None:
    context = _context(
        allow_media_grounding_for_conversation=True,
        core_model_supports_vision=True,
        reply_context=ChatReplyContext(
            message_id="msg-image",
            role="user",
            content_excerpt="这个是谁",
            is_explicit_reply=False,
            references_prior_turn=True,
            structured_payload={"attachments": [{"attachment_id": "att-image", "kind": "image"}]},
        ),
    )

    assert resolve_effective_turn_attachments(context, resolver=_NULL_RESOLVER) == []


def test_effective_turn_attachments_deduplicate_current_and_reply_refs() -> None:
    context = _context(
        allow_media_grounding_for_conversation=True,
        core_model_supports_vision=True,
        attachments=[{"attachment_id": "att-image", "kind": "image"}],
        reply_context=ChatReplyContext(
            message_id="msg-image",
            role="user",
            content_excerpt="这个是谁",
            is_explicit_reply=True,
            references_prior_turn=True,
            structured_payload={"attachments": [{"attachment_id": "att-image", "kind": "image"}]},
        ),
    )

    assert resolve_effective_turn_attachments(context, resolver=_NULL_RESOLVER) == [{"attachment_id": "att-image", "kind": "image"}]


def test_effective_turn_attachments_resolve_reply_target_managed_payload() -> None:
    context = _context(
        allow_media_grounding_for_conversation=True,
        core_model_supports_vision=True,
        reply_context=ChatReplyContext(
            message_id="msg-image",
            role="user",
            content_excerpt="这个是谁",
            is_explicit_reply=True,
            references_prior_turn=True,
            structured_payload={
                "attachments": [
                    {
                        "attachment_id": "att-image",
                        "kind": "image",
                        "original_name": "image.png",
                        "parse_status": "not_applicable",
                    }
                ]
            },
        ),
    )

    attachments = resolve_effective_turn_attachments(
        context,
        resolver=_FakeReadService(),
    )

    assert attachments == [
        {
            "attachment_id": "att-image",
            "turn_id": "turn-1",
            "kind": "image",
            "original_name": "image.png",
            "mime_type": "image/png",
            "storage_path": "/runtime/chat/image.png",
            "parse_status": "not_applicable",
        }
    ]


def test_missing_permission_filters_images_even_if_kind_only_known_after_resolution() -> None:
    context = _context(
        core_model_supports_vision=True,
        attachments=[{"kind": "file", "mime_type": "image/png"}, {"kind": "pdf"}],
        reply_context=ChatReplyContext(
            message_id="msg", role="user", content_excerpt="reference", is_explicit_reply=True,
            references_prior_turn=True, structured_payload={"attachments": [{"attachment_id": "att-image"}]},
        ),
    )
    assert resolve_effective_turn_attachments(context, resolver=_FakeReadService()) == [{"kind": "pdf"}]


@pytest.mark.parametrize("missing", ["user_id", "session_id"])
def test_managed_reply_never_borrows_a_missing_owner_from_message_payload(missing):
    reply = ChatReplyContext(
        message_id="ref", role="user", content_excerpt="", is_explicit_reply=True,
        references_prior_turn=True, structured_payload={"attachments": [{"attachment_id": "ref"}]},
    )
    context = _context(reply_context=reply)
    setattr(context, missing, "")
    resolver = Mock()
    resolve_effective_turn_attachments(context, resolver=resolver)
    resolver.get_attachment_payload.assert_not_called()

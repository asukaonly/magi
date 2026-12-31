"""Check image access at the chat prompt and provider boundaries, without network I/O."""
from __future__ import annotations

import base64
import json
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from _shared.chat_handler import assembled_prompt, chat_dependencies
from magi.agent.task_agents.common import IncomingFactKind, UserMessagePayload
from magi.context.contracts import PromptPackage


from magi.agent.task_agents.handlers.run_contracts import AgentRun
from magi.agent import message_utils
from magi.agent.execution.function_calling.model_capability_flow import _messages_contain_images
from magi.agent.task_agents.common import CapabilitySelection
from magi.agent.task_agents.handlers.contracts import ChatExecutionRequest, ChatReplyContext, ChatRuntimeContext, TurnAdmissionDecision
from magi.agent.task_agents.handlers.handlers import AgentRunHandler
from magi.chat.attachment_storage import LocalChatAttachmentStorage
from magi.chat.task_agent import chat_task_agent
from magi.config.models import AppConfig
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT
from magi.control.run_control import null_run_control
from magi.core.chat_assets.mutations import run_chat_asset_mutation
from magi.llm.provider_bridge.responses import ProviderBridgeResponseMixin

_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="


@pytest.mark.asyncio
@pytest.mark.parametrize("permission", [False, True, None])
@pytest.mark.parametrize("vision", [False, True])
@pytest.mark.parametrize("reply", [False, True])
async def test_image_permission_reaches_both_provider_formats(monkeypatch, permission, vision, reply):
    preferences = {} if permission is None else {"allow_media_grounding_for_conversation": permission}
    config = AppConfig()
    config.llm.selections["core"].capabilities.vision = vision
    monkeypatch.setattr(chat_task_agent, "get_user_preference", preferences.get)
    monkeypatch.setattr(chat_task_agent, "get_config", lambda: config)
    monkeypatch.setattr(chat_task_agent, "is_conversation_rhythm_enabled", lambda: False)
    prefs = chat_task_agent._resolve_chat_runtime_preferences()
    image = await run_chat_asset_mutation(
        LocalChatAttachmentStorage().store_image_attachment,
        session_id="s1", turn_id="t1", original_name="dot.png",
        content=base64.b64decode(_PNG), mime_type="image/png",
    )
    item = dict(asdict(image), turn_id="t1")
    resolver = Mock()
    resolver.get_attachment_payload.return_value = item
    read = Mock(wraps=message_utils.open_managed_chat_attachment)
    monkeypatch.setattr(message_utils, "open_managed_chat_attachment", read)
    prompt = AsyncMock(return_value=PromptPackage(assembled_prompt(), DEFAULT_HEADLESS_SYSTEM_PROMPT))
    handler = AgentRunHandler(chat_dependencies(
        run_plan_store=None, model_context_port_factory=None, attachment_resolver=resolver,
        context_service=SimpleNamespace(build_prompt_package=prompt),
    ))
    target = ChatReplyContext(
        message_id="msg", role="user", content_excerpt="saved message", is_explicit_reply=True,
        references_prior_turn=True, structured_payload={"attachments": [item]},
    )
    resource = {"kind": "mcp_resource", "resolved_text": "retained resource"}
    context = ChatRuntimeContext(
        agent_id="u1", agent_type="chat", latest_fact=None, recent_facts=[], batch_facts=[], conversation_history=[],
        incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
        user_id="u1", session_id="s1", active_run=AgentRun("s1", "r1", revision=1), runtime_key="chat",
        latest_user_message="describe", recent_tool_errors=[],
        latest_payload=UserMessagePayload(
            user_id="u1", session_id="s1", content="describe", turn_id="t2" if reply else "t1",
            attachments=[resource] if reply else [resource, item],
        ),
        reply_context=target if reply else None,
        allow_media_grounding_for_conversation=prefs.allow_media_grounding_for_conversation,
        core_model_supports_vision=prefs.core_model_supports_vision,
        history=[{"role": "user", "content": [
            {"type": "text", "text": "old text"},
            {"type": "image", "data": "old-pixels"},
            {"type": "image_url", "image_url": {"url": "old-pixels"}},
            {"type": "input_image", "image_url": "old-pixels"},
        ]}],
    )
    request = await handler.build_request(ChatExecutionRequest(
        mode=None, context=context,
        admission=TurnAdmissionDecision(run_kind="unified_agent_run", execution_mode=None),
        capabilities=CapabilitySelection(),
    ))
    run = handler._build_agent_run_request(
        request, execution_workspace=None, turn_id="t2" if reply else "t1", control=null_run_control(),
    )
    assert resolver.get_attachment_payload.call_count == int(reply and permission is not False and vision)
    messages = message_utils.append_latest_user_message(
        run.conversation_history, run.turn, resolver=resolver, history_token_budget=None, reply_context=run.reply_context,
    )
    allowed = permission is not False and vision
    assert prompt.await_args.kwargs["attachments"] == run.turn.attachments == ([resource, item] if allowed else [resource])
    assert _messages_contain_images(messages) is allowed
    assert read.call_count == int(allowed)
    if not allowed:
        resolver.get_attachment_payload.assert_not_called()
    bridge = ProviderBridgeResponseMixin()
    for wire in (bridge._convert_messages_to_openai(messages), bridge._convert_messages_to_anthropic(messages)):
        body = json.dumps(wire)
        assert body.count(_PNG) == int(allowed)
        assert "old-pixels" not in body and "old text" in body
        assert "retained resource" in body and "describe" in body
        assert ("saved message" in body) is reply
    assert context.history[0]["content"][1]["data"] == "old-pixels"

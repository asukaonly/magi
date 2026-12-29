"""Tests for ChatTaskAgent wiring channel delivery into ChatExecutionCoordinator.

A delivery-dispatcher resolver injection point lets tests pass a stub without
depending on the runtime container.
"""

from __future__ import annotations


import pytest

pytestmark = pytest.mark.usefixtures("bound_chat_reader")

from magi.chat.task_agent.chat_task_agent import ChatTaskAgent


class _FakeLLMAdapter:
    model_name = "fake-model"
    supports_embeddings = False


@pytest.mark.parametrize("binding", ["injected", "explicit_none", "default"])
def test_chat_assembly_shares_dependencies_between_both_coordinators(binding):
    from unittest.mock import Mock

    dispatcher = Mock() if binding == "injected" else None
    conversation_log = object() if binding == "injected" else None
    shared_skill_runner = object()
    projection_repositories = object()
    delivery_resolver = Mock(return_value=dispatcher)
    log_resolver = Mock(return_value=conversation_log)
    dependencies = (
        {}
        if binding == "default"
        else {
            "delivery_dispatcher_resolver": delivery_resolver,
            "conversation_log_resolver": log_resolver,
        }
    )
    agent = ChatTaskAgent(
        agent_id="u-chat",
        llm_adapter=_FakeLLMAdapter(),
        skill_runner=shared_skill_runner,
        user_projection_repositories=projection_repositories,
        **dependencies
    )
    for coordinator in (agent._coordinator, agent._session_run_coordinator):
        assert coordinator._delivery_dispatcher is dispatcher
        assert coordinator._conversation_log is conversation_log
    assert agent.function_calling_orchestrator.skill_runner is shared_skill_runner
    assert agent.prompt_context_assembler.user_profile_service._repositories is projection_repositories
    assert agent._postprocess_service._delivery is dispatcher
    assert agent._preview_publisher is dispatcher
    if binding != "default":
        delivery_resolver.assert_called_once_with()
        log_resolver.assert_called_once_with()

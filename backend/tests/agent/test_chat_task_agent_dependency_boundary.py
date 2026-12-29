"""Boundary tests for chat task-agent runtime assembly."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from dependency_injector import providers

from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.chat.task_agent import runtime_execution_builder
from magi.chat.task_agent.runtime_dependencies import (
    ChatTaskAgentRuntimeConfig,
)


def test_chat_assembly_receives_the_selected_dependencies(monkeypatch, bound_chat_reader) -> None:
    from magi.chat.task_agent import chat_task_agent
    from magi.config.models import RuntimeSettings

    original = chat_task_agent.build_chat_task_agent_runtime_parts
    configs = []

    def assemble(config: ChatTaskAgentRuntimeConfig, callbacks):
        configs.append(config)
        return original(config, callbacks)

    monkeypatch.setattr(chat_task_agent, "build_chat_task_agent_runtime_parts", assemble)
    settings = RuntimeSettings(chat_history_cache_max_sessions=73)
    memory = object()
    agent = ChatTaskAgent(agent_id="first", runtime_settings=settings, memory=memory)
    config, = configs
    assert config.agent_id == agent.agent_id
    assert config.history_cache_max_sessions == 73
    assert config.memory is memory


def test_optional_runtime_dependency_requires_explicit_absence() -> None:
    assert runtime_execution_builder._resolve_optional_runtime_dependency(None) is None

    def _broken_resolver() -> object:
        raise ModuleNotFoundError(
            "No module named 'broken.internal'",
            name="broken.internal",
        )

    with pytest.raises(ModuleNotFoundError) as exc_info:
        runtime_execution_builder._resolve_optional_runtime_dependency(
            _broken_resolver,
        )
    assert exc_info.value.name == "broken.internal"


def test_chat_trace_dependency_initialization_failure_is_not_hidden(
    monkeypatch: pytest.MonkeyPatch,
    bound_chat_reader,
) -> None:
    from magi.runtime_trace.chat_trace import read_service

    class _BrokenChatTraceReadService:
        def __init__(self, *, db_path) -> None:
            raise RuntimeError("trace startup failed")

    monkeypatch.setattr(
        read_service,
        "ChatTraceReadService",
        _BrokenChatTraceReadService,
    )

    with pytest.raises(RuntimeError, match="trace startup failed"):
        ChatTaskAgent(agent_id="trace-failure")


def test_chat_agents_share_container_owned_trace_reader(bound_chat_reader) -> None:
    from magi.core.container import get_container

    trace_reader = SimpleNamespace()
    provider = get_container().chat_trace_read_service
    with provider.override(providers.Object(trace_reader)):
        first = ChatTaskAgent(agent_id="first")
        second = ChatTaskAgent(agent_id="second")

    assert first.postprocess_service._trace_read_service is trace_reader
    assert second.postprocess_service._trace_read_service is trace_reader


def test_chat_agent_requires_explicit_storage_binding() -> None:
    with pytest.raises(RuntimeError, match="chat_read_service binding is not initialized"):
        ChatTaskAgent(agent_id="unconfigured")

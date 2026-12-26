"""Handler and coordinator assembly for the chat task agent."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial

from magi.agent.task_agents.common import (
    FactOnlyHandler,
)
from magi.agent.task_agents.handlers import ExecutionHandlerRegistry
from magi.agent.task_agents.handlers.handlers import (
    ChatHandlerDependencies,
    AgentRunHandler,
    build_common_handler_dependencies,
)
from magi.chat.task_agent.coordinator import ChatExecutionCoordinator
from magi.chat.task_agent.model_context_port import ChatModelContextPort
from magi.tools.registry import tool_registry

from .forget_handler import ForgetHandler
from .previous_exchange import original_participation
from .remember_handler import RememberHandler
from .runtime_context_builder import ChatContextRuntimeParts
from .runtime_contracts import (
    ChatTaskAgentRuntimeCallbacks,
    ChatTaskAgentRuntimeConfig,
)
from .runtime_execution_builder import ChatExecutionRuntimeParts


@dataclass(slots=True)
class ChatHandlerRuntimeParts:
    handler_registry: ExecutionHandlerRegistry
    coordinator: ChatExecutionCoordinator


def build_chat_handler_runtime_parts(
    config: ChatTaskAgentRuntimeConfig,
    callbacks: ChatTaskAgentRuntimeCallbacks,
    context_parts: ChatContextRuntimeParts,
    execution_parts: ChatExecutionRuntimeParts,
) -> ChatHandlerRuntimeParts:
    handler_deps = _build_handler_dependencies(
        config,
        callbacks,
        context_parts=context_parts,
        execution_parts=execution_parts,
    )
    agent_run_handler = AgentRunHandler(handler_deps)
    handler_registry = _build_handler_registry(handler_deps, config)
    coordinator = _build_coordinator(
        config,
        callbacks,
        context_parts=context_parts,
        execution_parts=execution_parts,
        handler_registry=handler_registry,
        agent_run_handler=agent_run_handler,
    )
    handler_deps.coordinator = coordinator
    return ChatHandlerRuntimeParts(
        handler_registry=handler_registry,
        coordinator=coordinator,
    )


def _build_handler_dependencies(
    config: ChatTaskAgentRuntimeConfig,
    callbacks: ChatTaskAgentRuntimeCallbacks,
    *,
    context_parts: ChatContextRuntimeParts,
    execution_parts: ChatExecutionRuntimeParts,
) -> ChatHandlerDependencies:
    return ChatHandlerDependencies(
        context_service=context_parts.context_service,
        prompt_service=context_parts.prompt_service,
        function_calling_orchestrator=execution_parts.function_calling_orchestrator,
        agent_id=config.agent_id,
        model_context_provider=context_parts.model_context_provider,
        run_plan_store=config.run_plan_store,
        attachment_resolver=context_parts.attachment_resolver,
        session_run_coordinator=execution_parts.session_run_coordinator,
        background_launch_service=config.background_launch_service,
        model_context_port_factory=(
            (
                lambda session_id, revision, persona_id: ChatModelContextPort(
                    store=config.chat_store,
                    session_id=session_id,
                    revision=revision,
                    persona_id=persona_id,
                )
            )
            if config.chat_store is not None
            else None
        ),
    )


def _build_handler_registry(
    handler_deps: ChatHandlerDependencies,
    config: ChatTaskAgentRuntimeConfig,
) -> ExecutionHandlerRegistry:
    handler_registry = ExecutionHandlerRegistry()
    common_handler_deps = build_common_handler_dependencies(handler_deps)
    handler_registry.register(FactOnlyHandler(common_handler_deps))
    handler_registry.register(RememberHandler(config.chat_store, config.unified_memory))
    handler_registry.register(ForgetHandler(config.chat_store, config.unified_memory))
    return handler_registry


def _build_coordinator(
    config: ChatTaskAgentRuntimeConfig,
    callbacks: ChatTaskAgentRuntimeCallbacks,
    *,
    context_parts: ChatContextRuntimeParts,
    execution_parts: ChatExecutionRuntimeParts,
    handler_registry: ExecutionHandlerRegistry,
    agent_run_handler: AgentRunHandler,
) -> ChatExecutionCoordinator:
    return ChatExecutionCoordinator(
        tool_registry=tool_registry,
        fact_classifier=context_parts.fact_classifier,
        handler_registry=handler_registry,
        agent_run_handler=agent_run_handler,
        capability_trace_callback=execution_parts.postprocess_service.record_capability_resolution,
        delivery_dispatcher=execution_parts.delivery_dispatcher,
        conversation_log=execution_parts.conversation_log,
        chat_receipt=partial(original_participation, config.chat_store) if config.chat_store is not None else None,
        attachment_resolver=context_parts.attachment_resolver,
    )

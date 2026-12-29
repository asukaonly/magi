"""Runtime dependency assembly facade for the chat task agent."""

from __future__ import annotations

from .runtime_context_builder import build_chat_context_runtime_parts
from .runtime_contracts import (
    ChatTaskAgentRuntimeCallbacks,
    ChatTaskAgentRuntimeConfig,
    ChatTaskAgentRuntimeParts,
    default_chat_read_service_factory,
)
from .runtime_execution_builder import build_chat_execution_runtime_parts
from .runtime_handler_builder import build_chat_coordinator


def build_chat_task_agent_runtime_parts(
    config: ChatTaskAgentRuntimeConfig,
    callbacks: ChatTaskAgentRuntimeCallbacks,
) -> ChatTaskAgentRuntimeParts:
    context_parts = build_chat_context_runtime_parts(config, callbacks)
    execution_parts = build_chat_execution_runtime_parts(
        config,
        callbacks,
        context_parts,
    )
    coordinator = build_chat_coordinator(config, context_parts, execution_parts)

    return ChatTaskAgentRuntimeParts(
        prompt_context_assembler=context_parts.prompt_context_assembler,
        chat_read_service=context_parts.chat_read_service,
        context_service=context_parts.context_service,
        context_assembler=context_parts.context_assembler,
        fact_classifier=context_parts.fact_classifier,
        session_run_coordinator=execution_parts.session_run_coordinator,
        postprocess_service=execution_parts.postprocess_service,
        function_calling_orchestrator=execution_parts.function_calling_orchestrator,
        preview_publisher=execution_parts.delivery_dispatcher,
        coordinator=coordinator,
    )


__all__ = [
    "ChatTaskAgentRuntimeCallbacks",
    "ChatTaskAgentRuntimeConfig",
    "ChatTaskAgentRuntimeParts",
    "build_chat_task_agent_runtime_parts",
    "default_chat_read_service_factory",
]

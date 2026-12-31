"""Construct chat contracts without bypassing their production defaults."""

from unittest.mock import AsyncMock, Mock

from magi.agent.execution.attachment_resolver import NullAttachmentResolver
from magi.agent.execution.function_calling import FunctionCallingOrchestrator
from magi.agent.execution.run_plan_port import RunPlanSource
from magi.agent.task_agents.common import IncomingFactKind, UserMessagePayload
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
from magi.agent.task_agents.handlers.handlers import ChatHandlerDependencies
from magi.chat.task_agent.prompt_service import ChatPromptService
from magi.context.schema import (
    IdentityConstraintContext, ProfileMemoryContext, PromptAssemblyContext,
    RuntimeSystemContext, SelfMemoryContext, ToolCatalogContext,
)
from magi.context.service import ContextAssemblyService


def assembled_prompt(**memory_fields) -> PromptAssemblyContext:
    return PromptAssemblyContext(
        identity_constraints=IdentityConstraintContext("", ""),
        self_memory=SelfMemoryContext(**memory_fields),
        profile_memory=ProfileMemoryContext(),
        runtime_system=RuntimeSystemContext("2026-01-01", "UTC", "test", "", "", "owner", "chat"),
        tool_catalog=ToolCatalogContext(),
    )


def chat_dependencies(**ports) -> ChatHandlerDependencies:
    return ChatHandlerDependencies(**{
        "context_service": Mock(spec=ContextAssemblyService),
        "prompt_service": ChatPromptService(),
        "function_calling_orchestrator": Mock(spec=FunctionCallingOrchestrator),
        "run_plan_store": Mock(spec=RunPlanSource),
        "notify_control_ready": AsyncMock(),
        "attachment_resolver": NullAttachmentResolver(),
        **ports,
    })


def chat_context(payload: UserMessagePayload, **overrides) -> ChatRuntimeContext:
    return ChatRuntimeContext(**{
        "user_id": payload.user_id, "session_id": payload.session_id,
        "agent_id": payload.user_id, "agent_type": "chat", "runtime_key": f"chat:{payload.user_id}",
        "latest_fact": None, "latest_payload": payload, "latest_user_message": payload.content,
        "recent_facts": [], "batch_facts": [], "history": [], "conversation_history": [],
        "incoming_fact_kind": IncomingFactKind.USER_MESSAGE, **overrides,
    })

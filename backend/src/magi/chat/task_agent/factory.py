"""Factory function for creating ChatTaskAgent instances."""

from __future__ import annotations

from typing import Any, Callable

from magi.config import AppConfig
from magi.chat import ChatRepository
from magi.memory import UnifiedMemoryStore
from magi.memory.hybrid_retrieval import HybridRetrievalService
from magi.runtime_trace import RuntimeTraceStore
from magi.user_profile.ports import UserProjectionRepositories

from magi.control.session_store import ControlSessionStore
from .run_cleanup import ChildRunCancellation
from .chat_task_agent import ChatTaskAgent


def create_chat_agent_factory(
    *,
    llm_adapter: Any,
    llm_pool: Any,
    memory: Any,
    unified_memory: UnifiedMemoryStore,
    user_projection_repositories: UserProjectionRepositories | None = None,
    post_turn_understanding_service: Any,
    hybrid_retrieval_service: HybridRetrievalService,
    skill_runner: Any,
    runtime_trace_store: RuntimeTraceStore | None,
    chat_store: ChatRepository | None,
    chat_read_service_factory: Callable[[], Any],
    config: AppConfig,
    background_launch_service: Any | None = None,
    permission_gateway_provider: Callable[[], Any] | None = None,
    delivery_dispatcher_resolver: Callable[[], Any] | None = None,
    conversation_log_resolver: Callable[[], Any] | None = None,
    message_bus: Any | None = None,
    run_plan_store: ControlSessionStore,
    child_runs: ChildRunCancellation | None,
) -> Callable[[str], ChatTaskAgent]:
    """Return a factory callable that creates ChatTaskAgent instances."""

    settings = config.agent.runtime.model_copy()

    def _create(agent_id: str) -> ChatTaskAgent:
        return ChatTaskAgent(
            agent_id=agent_id,
            llm_adapter=llm_adapter,
            llm_pool=llm_pool,
            memory=memory,
            unified_memory=unified_memory,
            user_projection_repositories=user_projection_repositories,
            post_turn_understanding_service=post_turn_understanding_service,
            hybrid_retrieval_service=hybrid_retrieval_service,
            runtime_settings=settings,
            skill_runner=skill_runner,
            runtime_trace_store=runtime_trace_store,
            chat_store=chat_store,
            chat_read_service_factory=chat_read_service_factory,
            background_launch_service=background_launch_service,
            permission_gateway_provider=permission_gateway_provider,
            delivery_dispatcher_resolver=delivery_dispatcher_resolver,
            conversation_log_resolver=conversation_log_resolver,
            message_bus=message_bus,
            run_plan_store=run_plan_store, child_runs=child_runs,
        )

    return _create

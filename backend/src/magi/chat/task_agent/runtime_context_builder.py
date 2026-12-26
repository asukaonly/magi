"""Context-facing runtime assembly for the chat task agent."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Callable

from magi.agent.execution.attachment_resolver import LazyAttachmentResolver
from magi.agent.runtime.types import TaskAgentType
from magi.chat import ChatReadRepository
from magi.chat.task_agent.context_assembler import ChatContextAssembler
from magi.chat.task_agent.fact_classifier import ChatFactClassifier
from magi.chat.task_agent.prompt_service import ChatPromptService
from magi.context import (
    ContextAssemblyService,
    ContextRetrievalService,
    PromptContextAssembler,
    PromptContextRenderer,
)
from magi.config.models import LLMScenario
from magi.llm.model_context import ModelContextProfile, unknown_model_context
from magi.context.recent_life_brief import RecentLifeBriefService
from magi.context.user_profile_service import UserProfileService

from .previous_exchange import owns_exchange, verified_original
from .runtime_contracts import (
    ChatTaskAgentRuntimeCallbacks,
    ChatTaskAgentRuntimeConfig,
    default_chat_read_service_factory,
)


@dataclass(slots=True)
class ChatContextRuntimeParts:
    chat_read_service_factory: Callable[[], ChatReadRepository]
    prompt_context_assembler: PromptContextAssembler
    prompt_context_renderer: PromptContextRenderer
    chat_read_service: ChatReadRepository
    attachment_resolver: LazyAttachmentResolver
    context_retrieval_service: ContextRetrievalService
    context_service: ContextAssemblyService
    context_assembler: ChatContextAssembler
    fact_classifier: ChatFactClassifier
    prompt_service: ChatPromptService
    model_context_provider: Callable[[], ModelContextProfile]


def build_chat_context_runtime_parts(
    config: ChatTaskAgentRuntimeConfig,
    callbacks: ChatTaskAgentRuntimeCallbacks,
) -> ChatContextRuntimeParts:
    chat_read_service_factory = (
        config.chat_read_service_factory or default_chat_read_service_factory
    )
    from magi.personality.persona_journal_service import get_persona_journal_service
    prompt_context_assembler = PromptContextAssembler(
        persona_journal_service_factory=get_persona_journal_service,
        user_profile_service=UserProfileService(
            unified_memory=config.unified_memory,
            repositories=config.user_projection_repositories,
        ),
        recent_life_brief_service=RecentLifeBriefService(config.unified_memory),
    )
    prompt_context_renderer = PromptContextRenderer()
    context_retrieval_service = ContextRetrievalService(
        unified_memory=config.unified_memory,
        retrieval_service=config.hybrid_retrieval_service,
        verify_exchange=partial(owns_exchange, config.chat_store) if config.chat_store is not None else None,
        verify_original=partial(verified_original, config.chat_store) if config.chat_store is not None else None,
    )

    model_context_provider = _build_model_context_provider(config)
    return ChatContextRuntimeParts(
        chat_read_service_factory=chat_read_service_factory,
        prompt_context_assembler=prompt_context_assembler,
        prompt_context_renderer=prompt_context_renderer,
        chat_read_service=chat_read_service_factory(),
        attachment_resolver=LazyAttachmentResolver(chat_read_service_factory),
        context_retrieval_service=context_retrieval_service,
        context_service=_build_context_service(
            config,
            callbacks,
            prompt_context_assembler=prompt_context_assembler,
            prompt_context_renderer=prompt_context_renderer,
            context_retrieval_service=context_retrieval_service,
        ),
        context_assembler=_build_context_assembler(config, chat_read_service_factory),
        fact_classifier=ChatFactClassifier(),
        prompt_service=ChatPromptService(
            llm_adapter=config.llm_adapter,
            llm_pool=config.llm_pool,
        ),
        model_context_provider=model_context_provider,
    )


def _build_model_context_provider(
    config: ChatTaskAgentRuntimeConfig,
) -> Callable[[], ModelContextProfile]:
    if config.llm_pool is not None:
        return lambda: config.llm_pool.resolve(LLMScenario.CORE).context
    return lambda: unknown_model_context(config.llm_adapter)


def _build_context_service(
    config: ChatTaskAgentRuntimeConfig,
    callbacks: ChatTaskAgentRuntimeCallbacks,
    *,
    prompt_context_assembler: PromptContextAssembler,
    prompt_context_renderer: PromptContextRenderer,
    context_retrieval_service: ContextRetrievalService,
) -> ContextAssemblyService:
    return ContextAssemblyService(
        agent_id=config.agent_id,
        agent_type=TaskAgentType.CHAT.value,
        prompt_context_assembler=prompt_context_assembler,
        prompt_context_renderer=prompt_context_renderer,
        retrieval_memory_provider=context_retrieval_service.build_retrieved_memory_payload,
        retrieval_memory_availability_provider=lambda: context_retrieval_service.is_available,
        memory=config.memory,
        session_workspace_provider=callbacks.session_workspace_provider,
    )


def _build_context_assembler(
    config: ChatTaskAgentRuntimeConfig,
    chat_read_service_factory: Callable[[], ChatReadRepository],
) -> ChatContextAssembler:
    return ChatContextAssembler(
        history_cache_max_sessions=config.history_cache_max_sessions,
        chat_store=config.chat_store,
        chat_read_service_factory=chat_read_service_factory,
        scenario_llm_pool=config.llm_pool,
        llm_adapter=config.llm_adapter,
    )

"""Compose the API's explicit lifecycle collaborators."""
from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ..api.runtime_dependencies import ApiRuntimeDependencies, ToolCommandRunner
from ..core.command_models import CommandDescriptor
from .context import RuntimeBootstrapContext


if TYPE_CHECKING:
    from ..chat_preview.relationship import TrialRuntime


def build_relationship_trial(context: RuntimeBootstrapContext) -> TrialRuntime | None:
    """Expose only original-author checks to the ephemeral relationship reader."""
    from ..chat.task_agent.previous_exchange import original_participation, owns_exchange, verified_original
    from ..chat_preview.relationship import TrialRuntime
    from ..personality.persona_journal_service import get_persona_journal_service

    journal = get_persona_journal_service()
    store = context.chat.store
    if journal is None or store is None or context.runtime_commands.full_clear_recovery_pending:
        return None

    def available() -> bool:
        return (not context.runtime_commands.full_clear_recovery_pending
                and journal is get_persona_journal_service() and store is context.chat.store)

    return TrialRuntime(
        journal=journal, chat_receipt=partial(original_participation, store),
        verify_exchange=partial(owns_exchange, store), verify_original=partial(verified_original, store),
        available=available,
    )


def _list_commands() -> list[CommandDescriptor]:
    from ..commands import CommandRegistry
    from ..skills.provider import resolve_skill_indexer
    from ..tools.registry import tool_registry

    return CommandRegistry(
        tool_registry=tool_registry, skill_indexer_provider=resolve_skill_indexer,
    ).list_descriptors()


def _command_runner(context: RuntimeBootstrapContext) -> ToolCommandRunner | None:
    from ..chat.command_transcript import CommandTranscript
    from ..chat.provider import get_chat_message_notifier
    from ..commands import CommandRunner
    from ..control.permission.provider import get_permission_gateway
    from ..tools.registry import tool_registry

    store = context.chat.store
    if store is None or context.runtime_commands.full_clear_recovery_pending:
        return None
    return CommandRunner(
        registry=tool_registry, permission_gateway_provider=get_permission_gateway,
        transcript=CommandTranscript(store, get_chat_message_notifier().broadcast_chat_message_upsert),
    )


def build_api_runtime_dependencies(context: RuntimeBootstrapContext) -> ApiRuntimeDependencies:
    """Read live owners so startup, recovery and teardown cannot leave stale exports."""
    control = context.control_plane.module
    wiring = getattr(control, "wiring", None)
    return ApiRuntimeDependencies(
        relationship_trial=partial(build_relationship_trial, context),
        command_catalog=_list_commands,
        command_runner=partial(_command_runner, context),
        user_projection_repositories=context.memory.user_projection_repositories,
        timeline_service=context.timeline.timeline_service,
        outreach_service=context.outreach.service,
        plugin_user_content_clear=context.plugins.user_content_clear_coordinator,
        channels_module=context.channels.module,
        control_user_content_clear=getattr(wiring, "user_content_clear", None),
        chat_memory_projection_clear=context.chat.memory_projection_clear_lifecycle,
        self_memory=context.personality.self_memory,
        runtime_trace_store=context.runtime_trace.store,
        runtime_trace_subscriber=context.runtime_trace.subscriber,
        llm_usage_subscriber=context.llm.llm_usage_subscriber,
        llm_usage_store=context.llm.llm_usage_store,
        llm_adapter_ready=context.llm.llm_adapter is not None,
        full_clear_recovery_pending=context.runtime_commands.full_clear_recovery_pending,
    )

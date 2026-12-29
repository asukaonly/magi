"""Agent tool facade for launching specialized worker agents."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from pydantic import ValidationError

from ..execution.child_context import ChildLaunchContext
from ..workers import ChildRunCoordinator
from ..workers.worker_launch_options import parse_worker_request, request_error
from ..workers.worker_state import WORKER_TOOL_TIMEOUT_SECONDS
from ..workers.worker_schema import (
    AGENT_TOOL_DESCRIPTION,
    build_worker_schema_examples,
    build_worker_schema_parameters,
)
from magi.tools.registry import ToolRegistry

# Use the SDK contracts directly (SDK-consistent) rather than re-importing the
# host's magi.tools.schema re-exports.
from magi_plugin_sdk import Tool, ToolExecutionContext, ToolResult, ToolSchema


class AgentTool(Tool):
    """Thin tool facade that delegates lifecycle governance to ChildRunCoordinator."""

    def __init__(self) -> None:
        self.coordinator = ChildRunCoordinator()
        super().__init__()

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="agent",
            description=AGENT_TOOL_DESCRIPTION,
            category="agent",
            version="1.0.0",
            author="Magi Team",
            parameters=build_worker_schema_parameters(),
            examples=build_worker_schema_examples(),
            timeout=WORKER_TOOL_TIMEOUT_SECONDS,
            dangerous=False,
            effect_class="external_write",
            effect_replay_policy="reconcilable",
            tags=["agent", "worker", "planning", "exploration"],
            metadata=_agent_tool_schema_metadata(),
        )

    def configure(
        self,
        llm_adapter,
        tool_registry_instance: Optional[ToolRegistry] = None,
        task_agent_manager=None,
        message_bus=None,
        runtime_trace_store=None,
        scenario_llm_pool=None,
        active_model_provider=None,
        permission_gateway_provider: Callable[[], Any] | None = None,
        background_task_manager: Any | None = None,
    ) -> None:
        """Inject runtime dependencies after bootstrap."""
        self.coordinator.configure(
            llm_adapter=llm_adapter,
            tool_registry_instance=tool_registry_instance,
            task_agent_manager=task_agent_manager,
            message_bus=message_bus,
            runtime_trace_store=runtime_trace_store,
            scenario_llm_pool=scenario_llm_pool,
            active_model_provider=active_model_provider,
            permission_gateway_provider=permission_gateway_provider,
            background_task_manager=background_task_manager,
        )

    async def clear_user_content(self) -> None:
        """Drain child work and discard retained assignments during a registry clear."""
        await self.coordinator.clear_user_content()

    async def validate_parameters(
        self,
        parameters: Dict[str, Any],
    ) -> tuple[bool, Optional[str]]:
        try:
            parse_worker_request(parameters)
        except ValidationError as exc:
            return False, request_error(exc)
        return True, None

    async def execute(
        self,
        parameters: Dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        if not isinstance(context, ChildLaunchContext):
            return ToolResult(success=False, error="A host child context is required", error_code="PERMISSION_DENIED")
        return await self.coordinator.execute(parameters=parameters, context=context)


def _agent_tool_schema_metadata() -> dict[str, object]:
    return {
        "task_intents": ["delegate_task"],
        "domains": ["orchestration"],
        "operations": ["delegate"],
        "query_shapes": ["self_contained_subtask"],
    }


__all__ = [
    "AgentTool",
]

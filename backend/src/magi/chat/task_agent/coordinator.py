"""Execution coordination for chat task agents."""

from __future__ import annotations

import inspect
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from magi.core.record_selection import SourceResolver
from magi.core.logger import get_logger
from magi.agent.execution.capability_resolver import CapabilityResolver
from magi.agent.task_agents.common import (
    CapabilitySelection,
    ExecutionHandlerRegistry,
    ExecutionResult,
)
from magi.agent.task_agents.handlers.contracts import (
    ChatExecutionRequest,
    ChatRuntimeContext,
    PreparedAgentRunRequest,
    TurnAdmissionDecision,
)
from magi.delivery.routing import build_delivery_plan
from .delivery_dispatch import ChatDeliveryDispatchPort
from .memory_access import turn_memory_use
from magi.memory.use_context import ChatReceipt, UseContext, current_use
from .turn_admission_service import ChatTurnAdmissionService

if TYPE_CHECKING:
    from magi.agent.task_agents.handlers.handlers import AgentRunHandler

logger = get_logger(__name__)


CapabilityTraceCallback = Callable[
    [ChatRuntimeContext, TurnAdmissionDecision, CapabilitySelection], Awaitable[None] | None
]


class ChatExecutionCoordinator:
    """Admit domain facts and build one unified model-facing run."""

    def __init__(
        self,
        *,
        tool_registry: Any,
        handler_registry: ExecutionHandlerRegistry,
        agent_run_handler: AgentRunHandler,
        capability_trace_callback: CapabilityTraceCallback | None = None,
        delivery_dispatcher: ChatDeliveryDispatchPort | None = None,
        conversation_log: Any | None = None,
        chat_receipt: ChatReceipt | None = None,
        resolve_source: SourceResolver | None = None,
    ) -> None:
        self._handler_registry = handler_registry
        self._agent_run_handler = agent_run_handler
        self._capability_trace_callback = capability_trace_callback
        self._delivery_dispatcher = delivery_dispatcher
        # When supplied, the conversation log records this run as a consumer
        # of visible messages so later retracts can propagate to dependents.
        self._conversation_log = conversation_log
        self._chat_receipt = chat_receipt
        self._resolve_source = resolve_source
        self._turn_admission_service = ChatTurnAdmissionService()
        self._capability_resolver = CapabilityResolver(tool_registry)

    async def memory_use(self, context: ChatRuntimeContext) -> UseContext:
        """Resolve the host-owned authority for the complete model-facing run."""
        return await turn_memory_use(
            context, self._delivery_dispatcher, chat_receipt=self._chat_receipt, resolve_source=self._resolve_source,
        )

    async def admit_context(self, context: ChatRuntimeContext) -> TurnAdmissionDecision:
        admission = self._turn_admission_service.resolve(context)
        use = current_use()
        if use and not use.permits_private(context.user_id, context.active_persona_id):
            admission.initial_read = None
            admission.allow_memory_lookup = False
            return admission
        if not admission.initial_read or self._delivery_dispatcher is None:
            return admission

        if not await self.pin_owner_delivery(context):
            admission.initial_read = None
        return admission

    async def pin_owner_delivery(self, context: ChatRuntimeContext) -> bool:
        """Freeze a verified native-only recipient before using private context."""
        if self._delivery_dispatcher is None:
            return False
        # Omitted destinations inherit the user's defaults. The verified plan
        # must also be the plan used to commit the response.
        try:
            plan = context.owner_recall_delivery_plan or await self._delivery_dispatcher.resolve_delivery_plan(context)
            native = build_delivery_plan(session_id=context.session_id, user_id=context.user_id)
        except (OSError, RuntimeError, TypeError, ValueError):
            logger.warning("chat.owner_recall_delivery_unresolved")
            return False
        if plan != native:
            return False
        context.owner_recall_delivery_plan = plan
        return True

    async def resolve_capabilities(
        self,
        context: ChatRuntimeContext,
        admission: TurnAdmissionDecision,
    ) -> CapabilitySelection:
        if admission.execution_mode is not None:
            return CapabilitySelection(reasoning=admission.reasoning)
        resolution = self._capability_resolver.resolve(
            pinned_tools=list(dict.fromkeys(rule.tool for rule in admission.skill_preapproval_rules)),
            required_tools=_attachment_resolver_tools(context),
            recent_tool_errors=context.recent_tool_errors,
            model_supports_tool_calls=context.core_model_supports_tool_calls,
        )
        admission.capability_resolution = resolution
        capabilities = CapabilitySelection(
            tools=list(resolution.initial_exposed_tools),
            reasoning="Stable resident, default, explicit, attachment, and continuity capabilities.",
        )
        if self._capability_trace_callback is not None:
            callback_result = self._capability_trace_callback(context, admission, capabilities)
            if inspect.isawaitable(callback_result):
                await callback_result
        return capabilities

    async def build_execution_request(
        self,
        context: ChatRuntimeContext,
        admission: TurnAdmissionDecision,
        capabilities: CapabilitySelection,
    ) -> ChatExecutionRequest:
        request = ChatExecutionRequest(
            mode=admission.execution_mode,
            context=context,
            admission=admission,
            capabilities=capabilities,
        )
        if request.mode is not None:
            return request
        return await self._agent_run_handler.build_request(request)

    async def execute_request(self, request: ChatExecutionRequest) -> ExecutionResult:
        if request.mode is None:
            if not isinstance(request, PreparedAgentRunRequest):
                raise TypeError("An ordinary agent run requires a prepared request")
            await self._record_consumed(request.context)
            return await self._agent_run_handler.execute(request)
        handler = self._handler_registry.get(request.mode)
        await self._record_consumed(request.context)
        return await handler.execute(request)

    async def _record_consumed(self, context: ChatRuntimeContext) -> None:
        session_id = context.session_id
        run = context.active_run
        if self._conversation_log is not None and session_id and run is not None and run.run_id:
            try:
                message_ids = await self._conversation_log.list_visible_message_ids(
                    session_id=session_id,
                )
            except Exception:
                logger.warning(
                    "ConversationLog.list_visible_message_ids failed",
                    exc_info=True,
                )
                message_ids = []
            if message_ids:
                try:
                    await self._conversation_log.record_consumed(
                        session_id=session_id,
                        run_id=run.run_id,
                        revision=run.revision,
                        message_ids=message_ids,
                    )
                except Exception:
                    logger.warning(
                        "ConversationLog.record_consumed failed",
                        exc_info=True,
                    )


def _attachment_resolver_tools(context: ChatRuntimeContext) -> list[str]:
    """Pin tools required to resolve current or explicitly replied-to assets."""

    names: list[str] = []

    def collect(items: object) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("resolver_tool") or "").strip()
            if name and name not in names:
                names.append(name)

    if payload := context.user_payload:
        collect(payload.attachments)
    if reply := context.explicit_reply_payload:
        collect(reply.get("asset_refs"))
        collect(reply.get("attachments"))
    return names

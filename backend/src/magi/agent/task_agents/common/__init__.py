"""Common execution building blocks shared by task agents."""

from .contracts import (
    AssistantResponsePlan,
    AssistantResponseSegment,
    BaseAdmissionDecision,
    BaseRuntimeContext,
    CapabilitySelection,
    ExecutionMode,
    ExecutionRequest,
    ExecutionResult,
    AgentRunExecutionResult,
    GenericFactPayload,
    IncomingFactKind,
    TaskFactPayload,
    UserMessagePayload,
)
from .handlers import (
    ExecutionHandler,
    ExecutionHandlerRegistry,
    FactOnlyHandler,
)

__all__ = [
    "AssistantResponsePlan",
    "AssistantResponseSegment",
    "BaseAdmissionDecision",
    "BaseRuntimeContext",
    "CapabilitySelection",
    "ExecutionHandler",
    "ExecutionHandlerRegistry",
    "ExecutionMode",
    "ExecutionRequest",
    "ExecutionResult",
    "FactOnlyHandler",
    "AgentRunExecutionResult",
    "GenericFactPayload",
    "IncomingFactKind",
    "TaskFactPayload",
    "UserMessagePayload",
]

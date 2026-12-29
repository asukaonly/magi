"""Runtime state contracts for worker agent execution."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from magi.control.cancel import EventCancelToken
from ..child_owner import ChildOwner
from ..execution.action_binding import ActionReceipt
from ..execution.evidence import EffectCounts
from ..execution.reasoning import ReasoningPolicy
from ..execution.child_preset import ChildRunPreset

DEFAULT_WORKER_MAX_ITERATIONS = 20
MAX_WORKER_MAX_ITERATIONS = 50
DEFAULT_WORKER_AWAIT_TIMEOUT_SECONDS = 300
MAX_WORKER_AWAIT_TIMEOUT_SECONDS = 300
WORKER_TOOL_TIMEOUT_SECONDS = 310


@dataclass
class WorkerRunState:
    """Runtime state for one worker execution."""

    worker_id: str
    child_run_id: str
    preset: ChildRunPreset
    description: str
    prompt: str
    parent_task_agent_type: str
    parent_task_agent_id: str
    target_task_agent_type: str
    target_task_agent_id: str
    owner: ChildOwner
    turn_id: str | None
    created_at: float
    reasoning_policy: ReasoningPolicy = field(default_factory=ReasoningPolicy)
    user_message_generation: int | None = None
    status: str = "running"
    updated_at: float = 0.0
    completed_at: float | None = None
    result: dict[str, Any] | None = None
    result_preview: str | None = None
    error: str | None = None
    failure_reason: str | None = None
    task: asyncio.Task | None = None
    cancel_token: EventCancelToken = field(default_factory=EventCancelToken)
    selected_tools: list[str] = field(default_factory=list)
    parent_context_summary: str = ""
    before_dispatch: Callable[[], Awaitable[None]] | None = field(default=None, repr=False)
    model_audience: tuple[str, str] | None = None
    allow_memory_lookup: bool = True
    started_at_ms: int = 0
    started_monotonic: float = 0.0
    startup_committed: bool = False
    settled_effects: EffectCounts | None = field(default=None, repr=False)
    observed_reads: tuple[ActionReceipt, ...] = field(default=(), repr=False)


def optional_string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None

"""Dataclasses and enums describing a background task and its event log.

These types are the serialization boundary between the runtime layer (phases
1+) and the persistence layer (phase 0). They intentionally carry no
behavior — the store owns IO, the manager owns lifecycle transitions.
"""

from __future__ import annotations

from magi.core.deadline import remaining_seconds
from magi.core.tool_scope import scoped_tools
from magi.agent.budget_root import TaskBudgetRoot
from magi.agent.execution.evidence import EffectCounts
from magi.agent.execution.task_budget import TaskCallUsage
from magi.core.model_priority import LLMRequestPriority

from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from enum import Enum
from time import time
from typing import Any
from uuid import uuid4

from magi_plugin_sdk.run_trigger import RunTrigger
from magi_plugin_sdk.storage_models.chat_terminal import chat_continuation_task_id
from pydantic.json_schema import SkipJsonSchema


class ScheduledTaskActive(RuntimeError):
    """A previous tick of this schedule owns a nonterminal execution."""

    def __init__(self, task_id: str) -> None:
        super().__init__("A scheduled task is already active")
        self.task_id = task_id


class BackgroundTaskStatus(str, Enum):
    """Lifecycle states for a background task.

    The valid transitions are:

    * ``pending`` → ``running`` (slot acquired) | ``cancelled``
    * ``running`` → ``cancelling`` | ``succeeded`` | ``partial`` | ``failed``
      | ``suspended_waiting_user``
    * ``suspended_waiting_user`` → ``running`` (user answered the prompt)
      | ``cancelling``
    * ``cancelling`` → ``cancelled``
    * ``failed`` / ``cancelled`` → ``pending`` on retry (new ``attempt_index``)

    Succeeded and partial tasks are terminal.
    """

    PENDING = "pending"
    RUNNING = "running"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"
    SUSPENDED_WAITING_USER = "suspended_waiting_user"

    @classmethod
    def terminal(cls) -> frozenset["BackgroundTaskStatus"]:
        return frozenset({cls.SUCCEEDED, cls.PARTIAL, cls.FAILED, cls.CANCELLED})

    @property
    def is_terminal(self) -> bool:
        return self in self.terminal()


class BackgroundTaskTriggerSource(str, Enum):
    """How a task was launched. Used for auditing and dispatcher metrics."""

    PLANNER = "planner"  # LLM planner returned run_in_background=true
    CLASSIFIER = "classifier"  # long-task classifier (LLM slow path)
    USER = "user"  # user message explicitly asked for background
    MANUAL = "manual"  # UI "move to background" action
    RULE = "rule"  # dispatcher rule fast-path match
    SCHEDULE = "schedule"  # scheduler-created agent task

    @classmethod
    def from_trigger(cls, trigger: "RunTrigger | None") -> "BackgroundTaskTriggerSource":
        """Derive the coarse launch-source enum from a unified ``RunTrigger``.

        ADR-0004 P3 makes ``RunTrigger`` the source of truth for run
        provenance; this folds its ``trigger_type`` down to the legacy
        auditing enum so a background task launched from a detaching chat run
        keeps its origin in metrics instead of being blanket-tagged. The rich
        provenance (e.g. the external channel) still lives on the ``trigger``
        itself — this is only the coarse bucket.

        A ``None`` trigger (a run predating trigger propagation) yields
        ``MANUAL`` — the historical detach default. Unknown / future trigger
        types degrade to ``RULE`` rather than raising.
        """
        if trigger is None:
            return cls.MANUAL
        return _TRIGGER_SOURCE_BY_TRIGGER_TYPE.get(trigger.trigger_type, cls.RULE)


# trigger_type → coarse BackgroundTaskTriggerSource. Defined at module level
# (resolved at call time by ``from_trigger``) so the mapping table is visible
# and testable on its own. Trigger types absent here fall through to ``RULE``.
_TRIGGER_SOURCE_BY_TRIGGER_TYPE: dict[str, BackgroundTaskTriggerSource] = {
    "user_message": BackgroundTaskTriggerSource.USER,
    "user_steer": BackgroundTaskTriggerSource.USER,
    "user_retract": BackgroundTaskTriggerSource.USER,
    "external_inbound": BackgroundTaskTriggerSource.USER,
    "scheduled": BackgroundTaskTriggerSource.SCHEDULE,
    "background_resume": BackgroundTaskTriggerSource.MANUAL,
    "source_event": BackgroundTaskTriggerSource.RULE,
    "agent_self": BackgroundTaskTriggerSource.RULE,
    "child_run_completed": BackgroundTaskTriggerSource.RULE,
    "batch": BackgroundTaskTriggerSource.RULE,
}


@dataclass(slots=True)
class BackgroundTaskSpec:
    """Immutable input used to (re-)launch a background task.

    A spec is created once at dispatch time and is preserved verbatim across
    retries; the mutable state lives on :class:`BackgroundTask`.
    """

    user_id: str
    session_id: str
    origin_turn_id: str
    title: str
    goal: str
    run_id: str = field(default_factory=lambda: uuid4().hex)
    selected_tools: list[str] = field(default_factory=list)
    skill_preapproval_rules: tuple[str, ...] = ()
    system_prompt: str = ""
    working_context: str = ""
    ephemeral_context: str | None = None
    execution_preset: str = "background"
    reasoning_policy: dict[str, Any] = field(default_factory=dict)
    parent_run_id: str | None = None
    serial_task_ids: tuple[str, ...] = ()
    final_response_json_mode: bool = False
    context_sources: tuple[dict[str, Any], ...] = ()
    workspace_path: str | None = None
    trigger_source: BackgroundTaskTriggerSource = BackgroundTaskTriggerSource.RULE
    # ADR-0004 P3: unified RunTrigger provenance carried alongside the legacy
    # trigger_source enum (additive). PR-3 will fold trigger_source into this so
    # chat / scheduler / batch all describe their run the same way.
    trigger: RunTrigger | None = None
    max_iterations: int | None = None
    timeout_seconds: int | None = None
    budget_root: TaskBudgetRoot | None = None
    """Root chat turn whose durable execution budget this task continues.

    Detached and chat-dispatched tasks set this value. Standalone scheduled,
    batch, and manually-created tasks leave it unset and use ``task_id`` as
    their background-owned budget identity.
    """
    before_dispatch: SkipJsonSchema[Callable[[], Awaitable[None]] | None] = field(default=None, repr=False, compare=False)
    requires_authorization: bool = False
    origin_owner_ref: str | None = None
    model_audience: tuple[str, str] | None = None
    allow_memory_lookup: bool = True
    agent_run_checkpoint: dict[str, Any] | None = None
    """Complete unified-loop checkpoint used for foreground handoff."""
    pending_message_id: str | None = None
    """Id of the placeholder ``background_task_pending`` chat message.

    When set, ``persist_completion_message`` will mark the pending row
    replaced by the freshly written completion row, so the UI displays
    exactly one entry for the task across its lifecycle.
    Only set by the ``/api/commands/run-skill-as-background`` flow
    today; legacy detach paths leave it ``None``.
    """

    def __post_init__(self) -> None:
        if self.max_iterations is not None and (type(self.max_iterations) is not int or self.max_iterations <= 0):
            raise ValueError("Background iteration limit must be a positive integer")
        if self.timeout_seconds is not None and (type(self.timeout_seconds) is not int or self.timeout_seconds <= 0):
            raise ValueError("Background timeout must be a positive integer")
        if self.execution_preset == "chat":
            raise ValueError("A background task cannot run as an interactive chat")
        self.selected_tools = scoped_tools(self.execution_preset, self.selected_tools, memory=self.allow_memory_lookup)
        self.requires_authorization = self.requires_authorization or self.before_dispatch is not None
        checkpoint = self.agent_run_checkpoint
        if checkpoint is None:
            return
        if self.budget_root != TaskBudgetRoot("chat", self.origin_turn_id):
            raise ValueError("Background checkpoint must match the original turn")
        checkpoint_run_id = str(checkpoint.get("run_id") or "").strip()
        if not checkpoint_run_id or checkpoint_run_id != self.run_id:
            raise ValueError("Background checkpoint must match the spec run_id")

    @property
    def unattended_origin(self) -> str | None:
        """Only explicit foreground handoffs retain an interactive origin."""
        if self.execution_preset in {"scheduled", "batch"}:
            return self.execution_preset
        if self.trigger_source is BackgroundTaskTriggerSource.SCHEDULE:
            return "scheduled"
        if self.trigger is not None and self.trigger.priority != "foreground":
            return "unattended"
        if (
            (self.budget_root is not None and self.budget_root.kind == "chat")
            or self.trigger_source in {BackgroundTaskTriggerSource.USER, BackgroundTaskTriggerSource.MANUAL}
        ):
            return None
        return "unattended"

    @property
    def model_priority(self) -> LLMRequestPriority:
        """Classify live work from its origin without persisting a second priority."""
        return LLMRequestPriority.LOW if self.unattended_origin else LLMRequestPriority.MEDIUM

    async def verify_access(self) -> None:
        """Never resume protected model input using a serialized grant."""
        remaining_seconds()
        if self.requires_authorization and self.before_dispatch is None:
            raise PermissionError("Background authorization expired")
        if self.before_dispatch is not None:
            await self.before_dispatch()

    def to_dict(self) -> dict[str, Any]:
        return {
            "requires_authorization": self.requires_authorization,
            "origin_owner_ref": self.origin_owner_ref,
            "allow_memory_lookup": self.allow_memory_lookup,
            "model_audience": list(self.model_audience) if self.model_audience else None,
            "user_id": self.user_id,
            "session_id": self.session_id,
            "origin_turn_id": self.origin_turn_id,
            "title": self.title,
            "goal": self.goal,
            "run_id": self.run_id,
            "selected_tools": list(self.selected_tools),
            "skill_preapproval_rules": list(self.skill_preapproval_rules),
            "system_prompt": self.system_prompt,
            "working_context": self.working_context,
            "ephemeral_context": self.ephemeral_context,
            "execution_preset": self.execution_preset,
            "reasoning_policy": deepcopy(self.reasoning_policy),
            "parent_run_id": self.parent_run_id,
            "serial_task_ids": list(self.serial_task_ids),
            "final_response_json_mode": self.final_response_json_mode,
            "context_sources": [deepcopy(item) for item in self.context_sources],
            "workspace_path": self.workspace_path,
            "trigger_source": self.trigger_source.value,
            "trigger": self.trigger.to_dict() if self.trigger else None,
            "max_iterations": self.max_iterations,
            "timeout_seconds": (
                int(self.timeout_seconds) if self.timeout_seconds is not None else None
            ),
            "task_budget_root_turn_id": self.budget_root.key if self.budget_root and self.budget_root.kind == "chat" else None,
            "task_budget_root_task_id": self.budget_root.key if self.budget_root and self.budget_root.kind == "background" else None,
            "agent_run_checkpoint": (
                deepcopy(self.agent_run_checkpoint)
                if self.agent_run_checkpoint is not None
                else None
            ),
            "pending_message_id": self.pending_message_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BackgroundTaskSpec":
        return cls(
            requires_authorization=data["requires_authorization"] is not False,
            origin_owner_ref=data.get("origin_owner_ref"),
            allow_memory_lookup=data["allow_memory_lookup"] is True,
            model_audience=tuple(data["model_audience"]) if data["model_audience"] is not None else None,
            user_id=str(data["user_id"]),
            session_id=str(data["session_id"]),
            origin_turn_id=str(data["origin_turn_id"]),
            title=str(data["title"]),
            goal=str(data["goal"]),
            run_id=str(data["run_id"]),
            selected_tools=list(data.get("selected_tools") or []),
            skill_preapproval_rules=tuple(data.get("skill_preapproval_rules") or ()),
            system_prompt=str(data.get("system_prompt") or ""),
            working_context=str(data.get("working_context") or ""),
            ephemeral_context=(
                str(data["ephemeral_context"])
                if data.get("ephemeral_context") is not None
                else None
            ),
            execution_preset=str(data.get("execution_preset") or "background"),
            reasoning_policy=dict(data.get("reasoning_policy") or {}),
            parent_run_id=(
                str(data["parent_run_id"]) if data.get("parent_run_id") is not None else None
            ),
            final_response_json_mode=bool(data.get("final_response_json_mode", False)),
            context_sources=tuple(
                deepcopy(item) for item in data.get("context_sources", []) if isinstance(item, dict)
            ),
            workspace_path=(
                str(data["workspace_path"]) if data.get("workspace_path") is not None else None
            ),
            trigger_source=BackgroundTaskTriggerSource(
                str(data.get("trigger_source") or BackgroundTaskTriggerSource.RULE.value)
            ),
            trigger=(
                RunTrigger.from_dict(data["trigger"]) if data.get("trigger") is not None else None
            ),
            serial_task_ids=tuple(data["serial_task_ids"]),
            max_iterations=data["max_iterations"],
            timeout_seconds=data.get("timeout_seconds"),
            budget_root=TaskBudgetRoot.from_references(
                turn_id=data.get("task_budget_root_turn_id"), task_id=data.get("task_budget_root_task_id"),
            ),
            agent_run_checkpoint=(
                deepcopy(data["agent_run_checkpoint"])
                if data.get("agent_run_checkpoint") is not None
                else None
            ),
            pending_message_id=(
                str(data["pending_message_id"])
                if data.get("pending_message_id") is not None
                else None
            ),
        )


@dataclass(slots=True)
class BackgroundTask:
    """Mutable runtime state for one background task.

    ``task_id`` is stable across retries; each retry bumps ``attempt_index``
    and clears ``started_at`` / ``finished_at`` / ``error`` / ``summary`` /
    ``result_payload`` before transitioning back to
    ``pending``.
    """

    task_id: str
    spec: BackgroundTaskSpec
    status: BackgroundTaskStatus = BackgroundTaskStatus.PENDING
    attempt_index: int = 0
    user_task_id: str | None = None
    summary: str | None = None
    result_payload: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    cancel_reason: str | None = None
    created_at: float = field(default_factory=time)
    started_at: float | None = None
    finished_at: float | None = None
    updated_at: float = field(default_factory=time)

    @property
    def needs_reconciliation(self) -> bool:
        if self.error in {"uncertain_effect", "unverified_effect", "shell_job_pending"}:
            return True
        if self.result_payload.get("delivery_status") == "uncertain":
            return True
        effects = self.result_payload.get("effects")
        return isinstance(effects, dict) and bool(
            effects.get("uncertain")
            or (effects.get("applied") and self.status in {BackgroundTaskStatus.CANCELLED, BackgroundTaskStatus.FAILED})
        )

    def retain_interrupted_counts(self, result: dict[str, Any]) -> None:
        """Discard late content while retaining validated effect and usage counts."""
        self.result_payload = {}
        effects = EffectCounts.from_payload(result.get("effects"))
        if effects and effects != EffectCounts():
            self.result_payload["effects"] = asdict(effects)
        usage = TaskCallUsage.from_payload(result.get("call_usage"))
        if usage:
            self.result_payload["call_usage"] = asdict(usage)

    @staticmethod
    def allocate_id() -> str:
        """Allocate the durable identity before acquiring work on behalf of this task."""
        return f"bg_{uuid4().hex[:16]}"

    @classmethod
    def new(cls, spec: BackgroundTaskSpec, *, task_id: str | None = None) -> "BackgroundTask":
        """Build a fresh task in ``pending`` state."""
        if spec.agent_run_checkpoint is not None:
            identity = chat_continuation_task_id(spec.origin_turn_id)
            if task_id is not None and task_id != identity:
                raise ValueError("A chat continuation cannot replace its task identity")
            task_id = identity
        now = time()
        return cls(
            task_id=task_id or cls.allocate_id(),
            spec=spec,
            status=BackgroundTaskStatus.PENDING,
            attempt_index=0,
            created_at=now,
            updated_at=now,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "spec": self.spec.to_dict(),
            "status": self.status.value,
            "attempt_index": int(self.attempt_index),
            "user_task_id": self.user_task_id,
            "summary": self.summary,
            "result_payload": dict(self.result_payload),
            "error": self.error,
            "cancel_reason": self.cancel_reason,
            "created_at": float(self.created_at),
            "started_at": (float(self.started_at) if self.started_at is not None else None),
            "finished_at": (float(self.finished_at) if self.finished_at is not None else None),
            "updated_at": float(self.updated_at),
        }


@dataclass(slots=True)
class BackgroundTaskEvent:
    """An append-only entry in the task's event log.

    Events are recorded for every state transition plus ad-hoc progress
    notes. The store guarantees insertion order but does not enforce any
    transition validity; the manager is the authority on legal transitions.
    """

    event_id: str
    task_id: str
    attempt_index: int
    event_type: str
    from_status: BackgroundTaskStatus | None
    to_status: BackgroundTaskStatus | None
    message: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time)

    @classmethod
    def transition(
        cls,
        *,
        task_id: str,
        attempt_index: int,
        from_status: BackgroundTaskStatus | None,
        to_status: BackgroundTaskStatus,
        message: str = "",
        payload: dict[str, Any] | None = None,
    ) -> "BackgroundTaskEvent":
        return cls(
            event_id=uuid4().hex,
            task_id=task_id,
            attempt_index=int(attempt_index),
            event_type="state_changed",
            from_status=from_status,
            to_status=to_status,
            message=message,
            payload=dict(payload or {}),
        )

    @classmethod
    def progress(
        cls,
        *,
        task_id: str,
        attempt_index: int,
        message: str,
        payload: dict[str, Any] | None = None,
    ) -> "BackgroundTaskEvent":
        return cls(
            event_id=uuid4().hex,
            task_id=task_id,
            attempt_index=int(attempt_index),
            event_type="progress",
            from_status=None,
            to_status=None,
            message=message,
            payload=dict(payload or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "task_id": self.task_id,
            "attempt_index": int(self.attempt_index),
            "event_type": self.event_type,
            "from_status": self.from_status.value if self.from_status is not None else None,
            "to_status": self.to_status.value if self.to_status is not None else None,
            "message": self.message,
            "payload": dict(self.payload),
            "created_at": float(self.created_at),
        }

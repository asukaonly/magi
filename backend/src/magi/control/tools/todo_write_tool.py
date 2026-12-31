"""``todo_write`` — versioned mutations for the current run plan."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from magi.control.provider import resolve_control_session_store
from magi.core.logger import get_logger
from magi.core.tool_context import ToolExecutionContext
from magi.control.session_store import ControlSessionClearedError
from magi.control.run_plan import RunPlanError, TodoProof, TodoStatus
from magi_plugin_sdk.tools import (
    Tool,
    ToolExecutionContext as PublicToolExecutionContext,
    ToolResult,
    ToolSchema,
)

logger = get_logger(__name__)


class _ItemPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str | None = None
    content: str | None = None
    proof: TodoProof | None = Field(default=None, description=(
        "Result to prove. Use reminder for a registered notification, task for a task change, schedule for a schedule operation, "
        "file_read for a whole file, tool for other tools, final_response for writing."
    ))
    target: str | None = Field(default=None, description=(
        "Omit for new tasks, reminders, schedules and text. Creation IDs come from evidence_refs. "
        "Otherwise use the path, attachment ID, recipient or existing object ID. Only proof=tool takes a tool name."
    ))
    status: TodoStatus | None = Field(default=None, strict=False)
    required: bool | None = None
    evidence_refs: list[str] | None = Field(default=None, description=(
        "Use only earlier evidence_ref IDs. Required at completion except for user_input and final_response."
    ))
    blocked_reason: str | None = None


class _PlanMutation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    plan_id: str | None = None
    expected_version: int = Field(ge=0)
    required: bool | None = None
    status: Literal["active", "blocked", "cancelled"] | None = None
    items: list[_ItemPatch]


def _rejected(error: str) -> ToolResult:
    return ToolResult(success=False, error=error, error_code="PLAN_REJECTED", metadata={"effect_state": "none"})


class TodoWriteTool(Tool):
    """Create or patch a runtime-owned plan using optimistic concurrency."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="todo_write",
            description=(
                "Create a plan with expected_version=0 and no plan_id. Update using the returned "
                "plan_id and version. New items require content and proof. Patch existing items by id. "
                "Use one item per result. Proof and set target are fixed. At most one item may be in_progress."
            ),
            category="control",
            effect_class="external_write",
            effect_replay_policy="reconcilable",
            input_schema=_PlanMutation.model_json_schema(),
            tags=["control", "todo"],
            timeout=5,
        )

    async def execute(
        self,
        parameters: dict[str, Any],
        context: PublicToolExecutionContext,
    ) -> ToolResult:
        if not isinstance(context, ToolExecutionContext):
            return _rejected("todo_write requires host execution context")
        sid = str(context.env_vars.get("session_id") or "").strip()
        run_id = str(context.env_vars.get("run_id") or "").strip()
        if not sid or not run_id:
            return _rejected("todo_write requires an active session and run")
        try:
            mutation = _PlanMutation.model_validate(parameters)
        except ValidationError as exc:
            return _rejected(str(exc.errors(include_input=False, include_url=False)))
        try:
            store = resolve_control_session_store()
        except RuntimeError as exc:
            return _rejected(str(exc))
        try:
            plan = await store.mutate_run_plan(
                sid,
                run_id=run_id,
                plan_id=mutation.plan_id,
                expected_version=mutation.expected_version,
                required=mutation.required,
                status=mutation.status,
                item_mutations=[item.model_dump(mode="json", exclude_none=True) for item in mutation.items],
                bind_target=context.bind_plan_target,
            )
        except (ControlSessionClearedError, RunPlanError) as exc:
            return _rejected(str(exc))
        logger.info("todo_write.mutated", session_id=sid, run_id=run_id, plan_id=plan.plan_id, version=plan.version)
        return ToolResult(success=True, data=plan.observation())


__all__ = ["TodoWriteTool"]

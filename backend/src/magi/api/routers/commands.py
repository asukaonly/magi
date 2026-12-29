"""REST API for user-invocable command execution from the `/`-picker.

`POST /api/commands/run` admits one explicit command per submission key and
records the call as a (command_invocation, command_result) pair in the
chat timeline. Permission gating reuses the existing PermissionGateway so
dangerous tools still go through brokered_prompter.

`GET /api/commands/` returns one catalog covering client controls, direct
tool commands, and skills. Inline skills are submitted as typed message
input; their rendered instructions never masquerade as user-authored text.

`POST /api/commands/run-skill-as-background` renders a skill and enqueues
it as a BackgroundTask so the sub-agent runs out of band and the user's
main chat session stays free. Used for skills marked ``context: fork``.
The completion is delivered back into the originating session's chat
transcript by the outreach completion producer (see :mod:`magi.outreach`)
as a ``background_task_completion`` chat message.
"""

from __future__ import annotations

from magi.core.tool_scope import run_allows_tool

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from ... import i18n as core_i18n
from ...agent.budget_root import TaskBudgetRoot
from magi_plugin_sdk.run_trigger import RunTrigger
from ...agent.background.contracts import BackgroundTaskSpec
from ...agent.background.manager import BackgroundTaskAdmissionBlockedError
from ...agent.background.provider import resolve_background_task_manager
from ...control.permission.provider import get_permission_gateway
from ...commands import CommandDescriptor, CommandRegistry, CommandRunner
from ...chat.command_transcript import CommandInProgress, CommandRunResult, CommandTranscript
from ...chat.errors import ChatMessageConflictError, ChatTurnConflictError
from ...chat.provider import get_chat_store, get_chat_message_notifier
from ...core.logger import get_logger
from magi.api.runtime_dependencies import require_chat_surface_write_service
from ...identity import CANONICAL_LOCAL_USER as DEFAULT_USER_ID
from ...skills.template import SkillTemplateError
from ...skills.expander import SkillExpansion, expand_skill
from ...skills.allowed_tools_rules import parse_allowed_tools, rules_to_strings
from ...skills.provider import resolve_skill_indexer
from ...skills.service_access import get_enabled_skill_names
from ...tools import tool_registry

logger = get_logger(__name__)


commands_router = APIRouter()


class RunCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    user_id: str = Field(default=DEFAULT_USER_ID)
    session_id: str = Field(..., min_length=1)
    tool_name: str = Field(..., min_length=1)
    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    invocation_text: str = Field(default="", description="Original /text typed by the user")
    workspace_path: str | None = None


class ListCommandsResponse(BaseModel):
    data: list[CommandDescriptor]


@commands_router.get("/", response_model=ListCommandsResponse)
async def list_user_invocable_commands() -> ListCommandsResponse:
    registry = CommandRegistry(
        tool_registry=tool_registry,
        skill_indexer_provider=resolve_skill_indexer,
    )
    return ListCommandsResponse(
        data=registry.list_descriptors()
    )


@commands_router.post("/run", response_model=CommandRunResult)
async def run_command(request: RunCommandRequest) -> CommandRunResult:
    runner = _build_runner()
    try:
        return await runner.run_tool_command(
            idempotency_key=request.idempotency_key,
            user_id=request.user_id,
            session_id=request.session_id,
            tool_name=request.tool_name,
            arguments=request.arguments,
            invocation_text=request.invocation_text,
            agent_id=request.user_id,
            workspace=request.workspace_path,
        )
    except CommandInProgress as exc:
        raise HTTPException(409, detail="Command already accepted. Verify the original outcome.") from exc
    except (ChatMessageConflictError, ChatTurnConflictError) as exc:
        raise HTTPException(409, detail="Command identity or session is no longer available.") from exc


def _build_runner() -> CommandRunner:
    return CommandRunner(
        registry=tool_registry,
        permission_gateway_provider=_safe_gateway_provider,
        transcript=CommandTranscript(get_chat_store(), get_chat_message_notifier().broadcast_chat_message_upsert),
    )


def _safe_gateway_provider() -> Any | None:
    try:
        return get_permission_gateway()
    except RuntimeError:
        return None


# ---------------------------------------------------------------------------
# Run a skill as a background task (context: fork)
# ---------------------------------------------------------------------------


class RunSkillAsBackgroundRequest(BaseModel):
    user_id: str = Field(default=DEFAULT_USER_ID)
    session_id: str = Field(..., min_length=1)
    skill_name: str = Field(..., min_length=1)
    arguments: list[str] = Field(default_factory=list)
    workspace_path: str | None = None
    origin_turn_id: str | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, strict=True)
    max_iterations: int | None = Field(default=None, ge=1, strict=True)


class RunSkillAsBackgroundResponse(BaseModel):
    task_id: str
    title: str
    invocation_text: str
    selected_tools: list[str]
    pending_message_id: str


def _expand_background_skill(request: RunSkillAsBackgroundRequest) -> SkillExpansion:
    try:
        expansion = expand_skill(
            skill_name=request.skill_name,
            arguments=request.arguments,
            user_id=request.user_id,
            session_id=request.session_id,
            workspace=request.workspace_path,
        )
    except SkillTemplateError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if expansion is None:
        raise HTTPException(
            status_code=404,
            detail=core_i18n.t(
                "commands.skills.not_found",
                fallback="Skill {skill_name!r} not found",
                skill_name=request.skill_name,
            ),
        )
    _ensure_background_skill(expansion, request.skill_name)
    return expansion


def _ensure_background_skill(expansion: SkillExpansion, skill_name: str) -> None:
    if skill_name not in set(get_enabled_skill_names()):
        raise HTTPException(
            status_code=403,
            detail=core_i18n.t(
                "commands.skills.disabled",
                fallback="Skill {skill_name!r} is disabled",
                skill_name=skill_name,
            ),
        )
    if not expansion.user_invocable:
        raise HTTPException(
            status_code=403,
            detail=core_i18n.t(
                "commands.skills.not_user_invocable",
                fallback="Skill {skill_name!r} is not user-invocable",
                skill_name=skill_name,
            ),
        )
    if expansion.context_mode != "fork":
        raise HTTPException(
            status_code=400,
            detail=core_i18n.t(
                "commands.skills.not_fork_context",
                fallback=(
                    "Skill {skill_name!r} is not declared context: fork."
                    " Submit inline skills through the typed message input."
                ),
                skill_name=skill_name,
            ),
        )


def _resolve_background_manager() -> Any:
    try:
        return resolve_background_task_manager()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _background_skill_title(expansion: SkillExpansion, skill_name: str) -> str:
    return expansion.invocation_text or f"/{skill_name}"


def _background_skill_spec(
    *,
    request: RunSkillAsBackgroundRequest,
    expansion: SkillExpansion,
    title: str,
    selected_tools: list[str],
    pending_message_id: str,
    skill_preapproval_rules: tuple[str, ...],
) -> BackgroundTaskSpec:
    return BackgroundTaskSpec(
        user_id=request.user_id,
        session_id=request.session_id,
        origin_turn_id=str(request.origin_turn_id or ""),
        title=title,
        goal=expansion.rendered_prompt,
        selected_tools=selected_tools,
        skill_preapproval_rules=skill_preapproval_rules,
        context_sources=(
            {
                "provider": "skill",
                "name": expansion.name,
                "arguments": list(request.arguments),
                "invocation_text": expansion.invocation_text,
                "rendered_prompt": expansion.rendered_prompt,
                "content_hash": expansion.content_hash,
                "context_mode": "fork",
                "allowed_tools": list(skill_preapproval_rules),
            },
        ),
        workspace_path=request.workspace_path,
        execution_preset="skill",
        trigger=RunTrigger(
            trigger_type="user_command", source_channel="commands", requester=request.user_id,
            priority="foreground", correlation=[request.origin_turn_id] if request.origin_turn_id else [],
        ),
        max_iterations=request.max_iterations,
        timeout_seconds=request.timeout_seconds,
        budget_root=TaskBudgetRoot("chat", request.origin_turn_id.strip()) if request.origin_turn_id else None,
        pending_message_id=pending_message_id,
    )


def _background_skill_response(
    *,
    task_id: str,
    title: str,
    expansion: SkillExpansion,
    selected_tools: list[str],
    pending_message_id: str,
) -> RunSkillAsBackgroundResponse:
    return RunSkillAsBackgroundResponse(
        task_id=task_id,
        title=title,
        invocation_text=expansion.invocation_text,
        selected_tools=selected_tools,
        pending_message_id=pending_message_id,
    )


@commands_router.post(
    "/run-skill-as-background",
    response_model=RunSkillAsBackgroundResponse,
)
async def run_skill_as_background(
    request: RunSkillAsBackgroundRequest,
) -> RunSkillAsBackgroundResponse:
    """Render a fork-context skill and enqueue it as a background task.

    Missing, disabled, non-user-invocable, and non-fork skills are rejected
    before any background state is created.
    """
    expansion = _expand_background_skill(request)
    manager = _resolve_background_manager()
    title = _background_skill_title(expansion, request.skill_name)
    preapproval_rules = [
        rule for rule in parse_allowed_tools(expansion.allowed_tools) if run_allows_tool("skill", rule.tool)
    ]
    selected_tools = list(dict.fromkeys(rule.tool for rule in preapproval_rules))
    serialized_preapproval_rules = tuple(rules_to_strings(preapproval_rules))

    writer = require_chat_surface_write_service()
    pending_message_id = writer.allocate_message_id()

    async def publish(task_id: str) -> None:
        await writer.create_background_task_pending_message(
            task_id=task_id,
            message_id=pending_message_id,
            user_id=request.user_id,
            session_id=request.session_id,
            title=title,
            trigger_type=spec.trigger.trigger_type,
            skill_name=expansion.name,
            invocation_text=expansion.invocation_text,
        )

    spec = _background_skill_spec(
        request=request,
        expansion=expansion,
        title=title,
        selected_tools=selected_tools,
        pending_message_id=pending_message_id,
        skill_preapproval_rules=serialized_preapproval_rules,
    )
    try:
        task = await manager.enqueue(spec, on_admitted=publish)
    except BackgroundTaskAdmissionBlockedError as exc:
        raise HTTPException(status_code=409, detail=core_i18n.t("background_tasks.errors.admission_blocked")) from exc
    return _background_skill_response(
        task_id=task.task_id,
        title=title,
        expansion=expansion,
        selected_tools=selected_tools,
        pending_message_id=pending_message_id,
    )

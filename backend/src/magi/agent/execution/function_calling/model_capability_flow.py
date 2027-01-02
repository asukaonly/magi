"""Model-capability admission and attachment grounding for agent runs."""

from __future__ import annotations

import json
from typing import Any

from ..failures import execution_failure_code
from ....config.models import ThinkingDepth
from ....core.logger import get_logger
from ....llm.streaming_events import stream_scope
from ....tools.system_tools import resolve_runtime_fact_tools
from ....utils.message_images import IMAGE_BLOCK_TYPES
from ....utils.model_context_messages import ModelContextItemKind, build_runtime_message, build_working_context_message
from magi.control.run_control import CancellationRaised, RetractRaised, RunControl, pre_poll_run_control
from ..context_fingerprint import stable_hash
from magi.runtime_trace.run_events import AgentRunEventType
from ..model_capabilities import ModelCapabilityProfile
from .run_input import AgentRunRequest
from .run_journal import FunctionCallingRunJournal
from .step_models import FunctionCallingStepState
from .tool_surface import fit_tool_surface
from .types import ExecutionOutcome

logger = get_logger(__name__)


class FunctionCallingModelCapabilityFlow:
    """Validate model support and convert images into sourced observations."""

    def __init__(self, host: Any, journal: FunctionCallingRunJournal) -> None:
        self._host = host
        self._journal = journal

    def admit_runtime_facts(
        self,
        *,
        state: FunctionCallingStepState,
        run_input: AgentRunRequest,
    ) -> None:
        """Expose universal runtime facts before journaling the effective tool set."""

        profile = run_input.model_capabilities or ModelCapabilityProfile.from_model_context(
            getattr(self._host, "_active_model_context", None)
        )
        if not profile.supports_tool_calls:
            return
        tool_registry = getattr(self._host, "tool_registry", None)
        build_tools_parameter = getattr(self._host, "_build_tools_parameter", None)
        if tool_registry is None or not callable(build_tools_parameter):
            return
        runtime_fact_tools = resolve_runtime_fact_tools(tool_registry)
        selected_tools = list(
            dict.fromkeys([*state.selected_tool_names, *runtime_fact_tools])
        )
        if selected_tools == state.selected_tool_names:
            return
        added_tools = [
            name for name in selected_tools if name not in state.selected_tool_names
        ]
        state.selected_tool_names = selected_tools
        state.tools = build_tools_parameter(selected_tools)
        logger.info(
            "agent_run.runtime_fact_tools_admitted",
            run_id=run_input.run_id,
            added_tools=added_tools,
            tool_count=len(selected_tools),
        )

    async def prepare(
        self,
        *,
        state: FunctionCallingStepState,
        run_input: AgentRunRequest,
        control: RunControl,
        thinking_depth: ThinkingDepth,
    ) -> ExecutionOutcome | None:
        profile = run_input.model_capabilities or ModelCapabilityProfile.from_model_context(
            getattr(self._host, "_active_model_context", None)
        )
        required_tools = state.required_tool_names
        has_images = _messages_contain_images(state.messages)
        if required_tools and not profile.supports_tool_calls:
            logger.warning(
                "agent_run.model_capability_blocked",
                run_id=run_input.run_id,
                reason_code="tool_calls_unsupported",
                has_images=has_images,
                tool_count=len(state.selected_tool_names),
                required_tool_count=len(required_tools),
            )
            return _unsupported_outcome(state, "tool_calls_unsupported")

        surface = fit_tool_surface(self._host, state, profile=profile)
        if surface.issue:
            return _unsupported_outcome(state, surface.issue)
        removed = surface.apply(state)
        if removed:
            logger.info(
                "agent_run.schema_capacity_reduced", run_id=run_input.run_id, removed_tools=removed,
                tool_count=len(state.selected_tool_names),
            )
        issue = profile.validate_run(has_images=has_images, tool_count=len(state.tools))
        if issue is None:
            return None
        if issue != "attachment_observation_required":
            logger.warning(
                "agent_run.model_capability_blocked",
                run_id=run_input.run_id,
                reason_code=issue,
                has_images=has_images,
                tool_count=len(state.selected_tool_names),
                required_tool_count=len(required_tools),
            )
            return _unsupported_outcome(state, issue)
        logger.info(
            "agent_run.attachment_grounding_started",
            run_id=run_input.run_id,
            tool_count=len(state.selected_tool_names),
            reasoning_depth=thinking_depth.value,
        )
        return await self._ground_attachments(
            state=state,
            run_input=run_input,
            control=control,
            thinking_depth=thinking_depth,
        )

    async def _ground_attachments(
        self,
        *,
        state: FunctionCallingStepState,
        run_input: AgentRunRequest,
        control: RunControl,
        thinking_depth: ThinkingDepth,
    ) -> ExecutionOutcome | None:
        grounding_message = build_working_context_message(
            "Attachment grounding step: inspect only the attached images. Return a "
            "compact JSON object with keys summary, visible_facts, uncertainty, and "
            "attachment_refs. Do not solve the broader task and do not expose hidden "
            "reasoning."
        )
        assert grounding_message is not None
        grounding_messages = [*state.messages, grounding_message]
        await self._journal.record_effective_context(
            state,
            mode="attachment_grounding",
            step_index=state.iteration,
            system_prompt=state.effective_system_prompt,
            messages=grounding_messages,
            tools=[],
        )
        if state.model_context_port is not None:
            await state.model_context_port.commit(
                messages=grounding_messages,
                turn_id=state.model_context_turn_id,
                run_id=state.run_id,
                step_index=state.iteration,
                system_prompt=state.effective_system_prompt,
                tools=[],
                boundary_kind="attachment_grounding",
                request_options={
                    "reasoning_depth": thinking_depth.value,
                    "timeout_seconds": run_input.llm_timeout_seconds,
                    "json_mode": True,
                },
            )
        try:
            async with stream_scope(None):
                response = await self._host._call_llm_without_tools(
                    system_prompt=state.effective_system_prompt,
                    messages=grounding_messages,
                    thinking_depth=(
                        state.reasoning_state.requested_depth if state.reasoning_state is not None else thinking_depth
                    ),
                    json_mode=True,
                    timeout_seconds=run_input.llm_timeout_seconds,
                    session_id=run_input.session_id,
                    turn_id=run_input.turn_id,
                    execution_preset=run_input.execution_preset,
                    execution_agent_id=run_input.execution_agent_id,
                    iteration=0,
                    control=control,
                    decision=state.decision("attachment_grounding"),
                )
            await pre_poll_run_control(control)
        except (CancellationRaised, RetractRaised):
            raise
        except Exception as exc:
            return ExecutionOutcome(
                status="failed",
                content="",
                failure_reason="attachment_observation_failed",
                error_text=execution_failure_code(exc),
                iterations=state.iteration,
            )

        observation = _normalize_attachment_observation(response.get("content"))
        state.messages = _strip_image_blocks(state.messages)
        state.messages.append(build_runtime_message(
            ModelContextItemKind.RUNTIME_OBSERVATION,
            "[Runtime attachment observation]\n"
            f"{json.dumps(observation, ensure_ascii=False, sort_keys=True)}\n"
            "Use this sourced observation in place of the raw images for subsequent tool steps.",
        ))
        if state.journal is not None:
            await state.journal.append(
                AgentRunEventType.ATTACHMENT_OBSERVED,
                step_index=0,
                payload={
                    "observation_hash": stable_hash(observation),
                    "observation_size_bytes": len(
                        json.dumps(observation, ensure_ascii=False, default=str).encode("utf-8")
                    ),
                },
            )
        logger.info(
            "agent_run.attachment_grounding_completed",
            run_id=run_input.run_id,
            observation_size_bytes=len(
                json.dumps(observation, ensure_ascii=False, default=str).encode("utf-8")
            ),
            visible_fact_count=len(observation.get("visible_facts") or []),
            uncertainty_count=len(observation.get("uncertainty") or []),
        )
        return None


def _unsupported_outcome(
    state: FunctionCallingStepState,
    reason_code: str,
) -> ExecutionOutcome:
    return ExecutionOutcome(
        status="suspended" if reason_code == "attachments_unsupported" else "failed",
        content="",
        failure_reason=reason_code,
        error_text=_model_capability_error(reason_code),
        iterations=state.iteration,
    )


def _messages_contain_images(messages: list[dict[str, Any]]) -> bool:
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        if any(
            isinstance(block, dict)
            and str(block.get("type") or "").strip() in IMAGE_BLOCK_TYPES
            for block in content
        ):
            return True
    return False


def _strip_image_blocks(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    stripped: list[dict[str, Any]] = []
    for message in messages:
        cloned = dict(message)
        content = cloned.get("content")
        if isinstance(content, list):
            cloned["content"] = [
                dict(block) if isinstance(block, dict) else block
                for block in content
                if not (
                    isinstance(block, dict)
                    and str(block.get("type") or "").strip() in IMAGE_BLOCK_TYPES
                )
            ]
        stripped.append(cloned)
    return stripped


def _normalize_attachment_observation(content: Any) -> dict[str, Any]:
    text = str(content or "").strip()
    if not text:
        return {
            "summary": "The model returned no attachment observation.",
            "visible_facts": [],
            "uncertainty": ["empty_model_observation"],
            "attachment_refs": [],
        }
    try:
        decoded = json.loads(text)
    except json.JSONDecodeError:
        decoded = {"summary": text}
    if not isinstance(decoded, dict):
        decoded = {"summary": text}
    return {
        "summary": str(decoded.get("summary") or "").strip(),
        "visible_facts": list(decoded.get("visible_facts") or []),
        "uncertainty": list(decoded.get("uncertainty") or []),
        "attachment_refs": list(decoded.get("attachment_refs") or []),
    }


def _model_capability_error(reason_code: str) -> str:
    return {
        "attachments_unsupported": (
            "The selected model cannot inspect the attached images. Choose a vision-capable "
            "model or remove the attachments."
        ),
        "tool_calls_unsupported": (
            "The selected model cannot execute the capabilities required by this run."
        ),
        "required_tool_unavailable": (
            "A required tool or its verification capability is missing, disabled or disallowed."
        ),
        "tool_schema_limit_exceeded": (
            "The initial capability set exceeds the selected model's tool-schema limit."
        ),
        "tool_schema_token_limit_exceeded": (
            "The initial capability schemas exceed the selected model's schema-token limit."
        ),
    }.get(reason_code, "The selected model does not support this run shape.")


__all__ = ["FunctionCallingModelCapabilityFlow"]

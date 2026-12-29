"""Durable journal projection for one function-calling run."""

from __future__ import annotations

import time
from typing import Any

from ..action_receipts import action_coverage, observed_file_reads
from ....core.logger import get_logger
from ..context_fingerprint import (
    context_source_refs,
    effective_context_fingerprint,
    message_fingerprints,
    stable_hash,
)
from magi.runtime_trace.run_events import AgentRunEventType

from ..contracts import RunContextManifest
from ..evidence import EffectCounts
from ..journal import AgentRunJournal
from ..task_budget import TaskCallUsage, current_task_budget, task_budget_snapshot
from .run_input import AgentRunRequest
from .step_models import FunctionCallingStepState
from .types import ExecutionOutcome

logger = get_logger(__name__)


class FunctionCallingRunJournal:
    """Own journal creation and privacy-safe run-event projection."""

    def __init__(self, host: Any) -> None:
        self._host = host

    async def start(
        self,
        state: FunctionCallingStepState,
        run_input: AgentRunRequest,
    ) -> None:
        reasoning_state = state.reasoning_state
        if reasoning_state is None:
            raise RuntimeError("Run reasoning state must be initialized before journaling")
        log_fields = {
            "run_id": run_input.run_id,
            "parent_run_id": run_input.parent_run_id,
            "session_id": run_input.session_id,
            "turn_id": run_input.turn_id,
            "execution_preset": run_input.execution_preset,
            "execution_agent_id": run_input.execution_agent_id,
            "resumed": run_input.checkpoint is not None,
            "step_index": state.iteration,
            "max_iterations": run_input.max_iterations,
            "tool_count": len(state.selected_tool_names),
            "tool_names": list(state.selected_tool_names),
            "context_sources": _compact_context_sources(run_input.context_sources),
            "capability_rejections": list(
                run_input.capability_resolution.get("rejected_tools", [])
            ),
            "reasoning_preference": run_input.reasoning_policy.preference.value,
            "reasoning_requested": reasoning_state.requested_depth.value,
            "reasoning_effective": reasoning_state.effective_depth.value,
            "reasoning_maximum": run_input.reasoning_policy.maximum_depth.value,
            "reasoning_escalation_budget": run_input.reasoning_policy.max_escalations,
            "reasoning_escalation_step": run_input.reasoning_policy.escalation_step,
        }
        logger.info(
            "agent_run.resumed" if run_input.checkpoint is not None else "agent_run.started",
            **log_fields,
        )
        journal = AgentRunJournal(
            run_id=run_input.run_id,
            turn_id=run_input.turn_id,
            session_id=run_input.session_id,
            user_id=run_input.user_id,
            store=getattr(self._host, "runtime_trace_store", None),
        )
        state.journal = journal
        state.input_privacy = run_input.input_privacy if run_input.is_root_chat else None
        admission = {
            **task_budget_snapshot(),
            "branch_id": run_input.run_id,
            "parent_run_id": run_input.parent_run_id,
            "instruction_version": state.instructions.version,
            "step_limit": run_input.max_iterations,
            "effective_step_limit": state.step_limit,
        }
        if run_input.checkpoint is not None:
            await journal.resume()
            await journal.append(
                AgentRunEventType.RUN_RESUMED,
                step_index=state.iteration,
                payload={
                    "checkpoint_reason": run_input.checkpoint.reason,
                    **admission,
                    "reasoning_state": reasoning_state.to_dict(),
                    "repair_iterations": state.repair_iterations,
                    "evidence": [item.to_ref().to_dict() for item in state.tool_evidence],
                },
            )
            return

        tool_schema_hashes = {
            str(tool.get("function", {}).get("name") or ""): stable_hash(tool)
            for tool in state.tools
            if str(tool.get("function", {}).get("name") or "")
        }
        model_context = getattr(self._host, "_active_model_context", None)
        await journal.record_manifest(
            RunContextManifest(
                run_id=run_input.run_id,
                turn_id=run_input.turn_id,
                session_id=run_input.session_id,
                user_id=run_input.user_id,
                prompt_assembly_version="unified-agent-v1",
                system_prompt_hash=stable_hash(state.effective_system_prompt),
                system_prompt_size_bytes=len(state.effective_system_prompt.encode("utf-8")),
                message_fingerprints=message_fingerprints(state.messages),
                tool_catalog=tuple(state.selected_tool_names),
                tool_schema_hashes=tool_schema_hashes,
                context_source_refs=context_source_refs(run_input.context_sources),
                provider=str(getattr(model_context, "provider_id", "unknown")),
                model=str(getattr(model_context, "model_id", "unknown")),
                reasoning_policy=run_input.reasoning_policy.to_dict(),
                created_at_ms=int(time.time() * 1000),
            )
        )
        await journal.append(
            AgentRunEventType.RUN_STARTED,
            payload={
                "execution_preset": run_input.execution_preset,
                **admission,
            },
        )
        await journal.append(
            AgentRunEventType.CONTEXT_PREPARED,
            payload={
                "message_count": len(state.messages),
                "tool_count": len(state.selected_tool_names),
            },
        )
        await journal.append(
            AgentRunEventType.CAPABILITIES_RESOLVED,
            payload={
                **run_input.capability_resolution,
                "initial_exposed_tools": list(state.selected_tool_names),
                "contextual_tools": sorted(state.contextual_resident_tools),
            },
        )
        await journal.append(
            AgentRunEventType.REASONING_POLICY_RESOLVED,
            payload={
                **run_input.reasoning_policy.to_dict(),
                **reasoning_state.to_dict(),
            },
        )

    async def record_effective_context(
        self,
        state: FunctionCallingStepState,
        *,
        mode: str,
        step_index: int,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> None:
        if state.journal is None:
            return
        reasoning_state = state.reasoning_state
        await state.journal.append(
            AgentRunEventType.CONTEXT_PREPARED,
            step_index=step_index,
            payload=effective_context_fingerprint(
                mode=mode,
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                reasoning_state=(
                    reasoning_state.to_dict() if reasoning_state is not None else {}
                ),
            ),
        )

    async def record_terminal(
        self,
        state: FunctionCallingStepState,
        outcome: ExecutionOutcome,
        *,
        released: int = 0,
    ) -> ExecutionOutcome:
        if outcome.status in {"retracted", "cancelled"}:
            outcome.stop_reason = outcome.status
        else:
            outcome.stop_reason = state.stop_reason or outcome.failure_reason or outcome.status
        outcome.effects = EffectCounts.collect(state.tool_evidence)
        budget = current_task_budget()
        if budget is not None:
            outcome.call_usage = TaskCallUsage(charged=budget.llm_calls, limit=budget.max_llm_calls)
        if outcome.effects.uncertain or outcome.failure_reason == "uncertain_effect":
            outcome.delivery_status = "uncertain"
        elif outcome.status in {"detached", "suspended"}:
            outcome.delivery_status = "pending"
        elif outcome.status == "completed" and action_coverage(state.instructions.text, state.tool_evidence).missing:
            outcome.delivery_status = "partial" if any(item.success for item in state.tool_evidence) else "none"
        elif outcome.status == "completed" and not state.stop_reason and not state.all_tools_failed:
            outcome.delivery_status = "completed"
        elif outcome.delivery_status != "none" and (
            any(item.success for item in state.tool_evidence) or (outcome.status == "completed" and outcome.content.strip())
        ):
            outcome.delivery_status = "partial"
        else:
            outcome.delivery_status = "none"
        if outcome.succeeded and state.execution_preset.startswith("child_"):
            outcome.observed_reads = observed_file_reads(state.tool_evidence)
        events = state.journal.events if state.journal else ()
        attempts = [event.payload for event in events if event.event_type is AgentRunEventType.MODEL_ATTEMPT]
        summary = {
            **task_budget_snapshot(),
            "branch_id": state.run_id,
            "branch_released": released,
            "branch_attempts": len(attempts),
            "branch_retries": sum(row["attempt"] > 1 for row in attempts),
            "branch_summaries": sum(row["call_reason"] == "context_compaction" for row in attempts),
            "branch_tool_batches": sum(event.event_type is AgentRunEventType.TOOL_PROGRESS for event in events),
            "branch_tool_results": sum(event.event_type is AgentRunEventType.TOOL_RESULT for event in events),
            "instruction_version": state.instructions.version,
            **outcome.receipt(),
        }
        reasoning_state = state.reasoning_state
        logger.info(
            "agent_run.terminal",
            **summary,
            run_id=state.run_id,
            failure_reason=outcome.failure_reason,
            repair_iterations=state.repair_iterations,
            evidence_count=len(state.tool_evidence),
            successful_evidence_count=sum(1 for item in state.tool_evidence if item.success),
            tool_failure_count=len(state.tool_failures),
            reasoning_requested=(
                reasoning_state.requested_depth.value if reasoning_state is not None else None
            ),
            reasoning_effective=(
                reasoning_state.effective_depth.value if reasoning_state is not None else None
            ),
            reasoning_escalations=(
                reasoning_state.escalation_count if reasoning_state is not None else 0
            ),
        )
        if state.journal is None:
            return outcome
        event_type = {
            "completed": AgentRunEventType.RUN_COMPLETED,
            "cancelled": AgentRunEventType.RUN_CANCELLED,
            "retracted": AgentRunEventType.RUN_CANCELLED,
            "suspended": AgentRunEventType.RUN_SUSPENDED,
            "detached": AgentRunEventType.RUN_SUSPENDED,
            "blocked": AgentRunEventType.RUN_BLOCKED,
        }.get(outcome.status, AgentRunEventType.RUN_FAILED)
        await state.journal.append(
            event_type,
            step_index=state.iteration,
            payload={
                **summary,
                "failure_reason": outcome.failure_reason,
                "evidence": [item.to_ref().to_dict() for item in state.tool_evidence],
                "reasoning_state": (
                    reasoning_state.to_dict() if reasoning_state is not None else {}
                ),
            },
        )
        return outcome


def _compact_context_sources(
    sources: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    """Return privacy-safe context availability fields for diagnostics."""

    compact: list[dict[str, Any]] = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        item = {
            key: source.get(key)
            for key in (
                "provider",
                "availability",
                "implicit_retrieval",
                "query_capability",
                "preset",
                "ownership",
            )
            if source.get(key) is not None
        }
        if item:
            compact.append(item)
    return compact


__all__ = ["FunctionCallingRunJournal"]

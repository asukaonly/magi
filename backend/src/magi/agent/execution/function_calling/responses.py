"""Final response and tool-result payload helpers for function-calling execution."""

from __future__ import annotations

from typing import Any

from magi.i18n import catalog_reply_locale, get_current_language, t

from ....utils.model_context_messages import build_working_context_message
from ...asset_refs import normalize_asset_ref_payload
from ..action_claims import unconfirmed_message
from ..action_receipts import action_coverage, receipt_gap
from ..contracts import CompletionDecision
from ..evidence import EffectCounts, ToolExecutionEvidence
from .postprocessor import FunctionCallingPostprocessor, has_reviewed_recall
from .step_models import FunctionCallingStepOutcome, FunctionCallingStepState
from .types import ExecutionOutcome, ToolCallResult


def terminal_step_outcome(
    state: FunctionCallingStepState, step: FunctionCallingStepOutcome,
) -> ExecutionOutcome:
    """Expose response payloads only for an accepted final answer."""
    failures = list(state.tool_failures)
    if step.status == "completed":
        usage = state.latest_context_usage
        return ExecutionOutcome(
            status="completed", content=step.content, iterations=step.iteration,
            tool_failures=failures, attachments=list(state.chat_attachments),
            message_payload=dict(state.message_payload or {}),
            context_usage=dict(usage) if isinstance(usage, dict) else None,
        )
    if step.status == "blocked":
        return ExecutionOutcome(
            status="blocked", delivery_status="none", content=step.content,
            failure_reason=step.failure_reason, iterations=step.iteration, tool_failures=failures,
        )
    if step.status == "cancelled":
        return ExecutionOutcome(
            status="cancelled", content="", iterations=step.iteration, tool_failures=failures,
        )
    return ExecutionOutcome(
        status="failed", content="", failure_reason=step.failure_reason, error_text=step.error_text,
        iterations=step.iteration, tool_failures=failures,
    )


def exhausted_task_outcome(
    *, user_input: str, evidence: list[ToolExecutionEvidence], iteration: int,
    failures: list[dict[str, Any]],
) -> ExecutionOutcome:
    """Preserve settled work without sending a prompt or copying a tool payload."""
    language = get_current_language(default="") or catalog_reply_locale(user_input)
    effects = EffectCounts.collect(evidence)
    coverage = action_coverage(user_input, evidence)
    reads = sum(item.success and item.effect_class == "read_only" for item in evidence)
    lines: list[str] = []
    if coverage.verified:
        lines.append(coverage.partial_message(user_input))
    elif effects.applied or reads:
        lines.append(t("chat.delivery.execution_receipt", language=language, reads=reads, effects=effects.applied))
    if effects.uncertain:
        lines.append(t("chat.delivery.execution_uncertain", language=language))
    partial = bool(lines) and not effects.uncertain
    if lines:
        lines.insert(0, t("chat.delivery.execution_budget_exhausted", language=language))
    return ExecutionOutcome(
        status="completed" if partial else "failed",
        content="\n".join(lines), iterations=iteration, tool_failures=list(failures),
        failure_reason=None if partial else "TASK_BUDGET_EXCEEDED",
        delivery_status="uncertain" if effects.uncertain else "partial" if partial else "none",
        effects=effects,
    )


def blocked_outcome_message(
    decision: CompletionDecision, content: str, *, user_input: str, evidence: list[ToolExecutionEvidence],
) -> str:
    """Never append an unsupported claim as a partial result, even on other failures."""
    if decision.reason_code in {"uncertain_effect", "unverified_effect"}:
        return unconfirmed_message(user_input, key="uncertain")
    gap = receipt_gap(user_input, content, evidence)
    if gap == "partial":
        return action_coverage(user_input, evidence, reply=content).partial_message(user_input)
    if gap:
        return unconfirmed_message(user_input, key=gap)
    language = get_current_language(default="") or catalog_reply_locale(user_input)
    if decision.reason_code == "plan_governance_unavailable":
        return t("chat.action.plan_unavailable", language=language)
    if decision.reason_code == "shell_job_pending":
        return t("chat.action.command_pending", language=language)
    if not content.strip():
        return t("chat.action.unconfirmed", language=language)
    return t("chat.action.unverified_result", language=language, content=content)


class FunctionCallingResponseMixin:
    """Build final-answer prompts and aggregate tool result presentation data."""

    _NON_REPLAN_ERROR_CODES: set[str]
    _TERMINAL_TOOL_ERROR_CODES: set[str]
    postprocessor: FunctionCallingPostprocessor

    def _build_tool_recovery_guidance(self) -> str:
        """Build concise tool-recovery rules injected on demand after a tool failure."""
        return (
            "Tool recovery rules:\n"
            "- Inspect the tool error before deciding the next step; keep decisions concrete and evidence-led.\n"
            "- Retry a temporary read failure only while recovery is plausible. Do not repeat a failed write, "
            "retryable=false, terminal=true, PROVIDER_CHALLENGE, NO_PROVIDERS_CONFIGURED, or PROVIDER_NOT_CONFIGURED call unchanged.\n"
            "- Narrow parameters/scope or switch to an alternative tool (e.g. scoped glob + file_read if grep is too broad); "
            "if a local scan is blocked outside the workspace without an explicit path, ask the user or use web-search."
        ).strip()

    def _build_final_response_guidance(
        self,
        messages: list[dict[str, Any]],
        *,
        force_plain_text: bool = False,
        system_prompt: str | None = None,
    ) -> str:
        """Build run-local finalization rules without mutating the system prompt."""

        rules = [
            "Final Response Rules:",
            "- Tools are no longer available in this step.",
            "- Do not emit tool calls, XML-like <tool_call> blocks, JSON tool payloads, or any protocol markup.",
            "- Use the existing evidence in the conversation and write the final answer directly.",
            "- When tool results conflict, prefer the later tool result over earlier plans, guesses, or dry-run output.",
            "- Treat successful verification and directory-listing tool results as the current state of the world.",
            "- Personality may shape phrasing but must not weaken validation or factual precision.",
            "- If a dry-run reports zero planned operations, do not tell the user to run the script unless later evidence proves work is still pending; explain whether the current state already appears complete or the script failed to match.",
            "- Return natural language only.",
        ]
        if force_plain_text:
            rules.extend(
                [
                    "- Do not ask to keep searching or mention missing tools.",
                    "- If evidence is incomplete, clearly state the limitation and still answer with the strongest grounded explanation you can.",
                ]
            )
        if self._messages_include_memory_query_guidance(messages, system_prompt=system_prompt):
            rules.extend(
                [
                    "- Treat memory_query results as the source of truth for historical recall in this turn.",
                    "- Do not replace missing recall results with implicit memory, prior assumptions, or guesses.",
                    "- Keep historical claims within the returned findings and coverage.",
                    "- Respect fact_guidance even on the final retry. Preserve uncertainty, ask one necessary "
                    "clarification or say what could not be confirmed. Never expose internal labels or IDs.",
                    "- Persona or tone may change phrasing, but must not broaden or distort memory evidence.",
                ]
            )
        reminder = (
            "This is the final retry. Write the answer in plain natural language only. "
            "Do not call tools, do not output <tool_call>, and do not output JSON."
            if force_plain_text
            else (
                "Use the gathered evidence and write the final answer now. "
                "Prefer the latest successful verification/listing result when describing "
                "current state. Do not call tools or output any tool markup."
            )
        )
        return "\n".join([*rules, "", reminder])

    def _build_final_response_messages(
        self,
        messages: list[dict[str, Any]],
        *,
        force_plain_text: bool = False,
        system_prompt: str | None = None,
    ) -> list[dict[str, Any]]:
        """Clone messages and append typed run-local finalization guidance."""

        final_messages = [dict(message) for message in messages]
        finalization_message = build_working_context_message(
            self._build_final_response_guidance(
                messages,
                force_plain_text=force_plain_text,
                system_prompt=system_prompt,
            )
        )
        if finalization_message is not None:
            final_messages.append(finalization_message)
        return final_messages

    @staticmethod
    def _messages_include_memory_query_guidance(
        messages: list[dict[str, Any]],
        *,
        system_prompt: str | None = None,
    ) -> bool:
        if system_prompt and "# Memory Query Guidance" in str(system_prompt):
            return True
        for message in messages:
            content = message.get("content")
            if "# Memory Query Guidance" in str(content or ""):
                return True
        return False

    def _should_allow_replan_after_failed_iteration(
        self,
        tool_results: list[ToolCallResult],
        *,
        available_tools: list[dict[str, Any]] | None = None,
    ) -> bool:
        error_codes = {
            str(result.error_code or "").strip()
            for result in tool_results
            if str(result.error_code or "").strip()
        }
        if not error_codes:
            return True
        if any(code in self._TERMINAL_TOOL_ERROR_CODES for code in error_codes):
            return False
        has_non_replan_error = any(code in self._NON_REPLAN_ERROR_CODES for code in error_codes)
        if not has_non_replan_error:
            return True
        if available_tools:
            failed_names = {str(result.tool_name) for result in tool_results}
            all_names = {str(tool.get("function", {}).get("name", "")) for tool in available_tools}
            if all_names - failed_names:
                return True
        return False

    def _extract_chat_attachments_from_tool_results(
        self,
        tool_results: list[ToolCallResult],
    ) -> list[dict[str, Any]]:
        attachments: list[dict[str, Any]] = []
        for result in tool_results:
            if not result.success or not isinstance(result.data, dict):
                continue
            tool_attachments = result.data.get("chat_attachments")
            if not isinstance(tool_attachments, list):
                continue
            for item in tool_attachments:
                if isinstance(item, dict):
                    attachments.append(dict(item))
        return attachments

    def _extract_assistant_message_payload_from_tool_results(
        self,
        tool_results: list[ToolCallResult],
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        for result in tool_results:
            if not isinstance(result.data, dict):
                continue

            data = result.data
            if has_reviewed_recall(getattr(result, "tool_name", ""), data):
                # Alternate payloads must not put hidden candidates back in the citation row.
                data = {"recall": self.postprocessor.reviewed_memory_citations(result)}
            nested_payload = data.get("assistant_payload")
            if isinstance(nested_payload, dict):
                payload = self._merge_assistant_message_payload(
                    payload,
                    normalize_asset_ref_payload(nested_payload),
                )

            if not result.success:
                continue

            normalized_result = normalize_asset_ref_payload(data)
            direct_payload: dict[str, Any] = {}
            asset_refs = normalized_result.get("asset_refs")
            if isinstance(asset_refs, list):
                direct_payload["asset_refs"] = [
                    dict(item) for item in asset_refs if isinstance(item, dict)
                ]
            historical_recall = data.get("recall")
            if isinstance(historical_recall, dict):
                recall_asset_refs = historical_recall.get("asset_refs")
                if isinstance(recall_asset_refs, list):
                    direct_payload["asset_refs"] = [
                        dict(item) for item in recall_asset_refs if isinstance(item, dict)
                    ]
                recalled_memories = self._compact_recalled_memories(historical_recall)
                if recalled_memories:
                    direct_payload["recalled_memories"] = recalled_memories
                recalled_memory_summary = self._compact_recalled_memory_summary(historical_recall)
                if recalled_memory_summary:
                    direct_payload["recalled_memory_summary"] = recalled_memory_summary
            payload = self._merge_assistant_message_payload(payload, direct_payload)
        return payload

    def _compact_recalled_memories(
        self,
        historical_recall: dict[str, Any],
        *,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        """Project a historical recall payload into the compact UI-facing form.

        Only the fields the chat shell needs to render the "called memories"
        row and its detail popover are surfaced here. Heavy fields like the
        full LLM-facing summary or trace metadata are intentionally dropped
        to keep the message payload small enough for SQLite/JSON
        round-tripping.
        """
        findings = historical_recall.get("findings")
        if not isinstance(findings, list):
            return []
        compact: list[dict[str, Any]] = []
        for finding in findings:
            if not isinstance(finding, dict):
                continue
            statement = str(finding.get("statement") or "").strip()
            if not statement:
                continue
            entry: dict[str, Any] = {
                "kind": str(finding.get("kind") or "event"),
                "source_layer": str(finding.get("source_layer") or "L1"),
                "statement": statement,
                "topic": str(finding.get("topic") or "").strip() or statement,
            }
            confidence = finding.get("confidence")
            if isinstance(confidence, (int, float)):
                entry["confidence"] = float(confidence)
            occurred_at = finding.get("occurred_at")
            if isinstance(occurred_at, (int, float)):
                entry["occurred_at"] = float(occurred_at)
            evidence_text = str(finding.get("evidence_text") or "").strip()
            if evidence_text:
                entry["evidence_text"] = evidence_text
            feedback_ref = str(finding.get("feedback_ref") or "").strip()
            if feedback_ref:
                entry["feedback_ref"] = feedback_ref
                record_kind, _, record_id = feedback_ref.partition(":")
                if record_kind in {"event", "assertion", "relationship"} and record_id:
                    entry["record_ref"] = {"kind": record_kind, "id": record_id}
                    if record_kind == "event":
                        entry["evidence_event_ids"] = [record_id]
            if finding.get("updated_at") is not None and entry["source_layer"] != "L1":
                entry["record_revision"] = finding["updated_at"]
            evidence_ids = finding.get("evidence_events")
            if isinstance(evidence_ids, list):
                normalized = list(dict.fromkeys(
                    value.strip() for value in evidence_ids if isinstance(value, str) and value.strip()
                ))
                if normalized:
                    entry["evidence_event_ids"] = normalized[:20]
            source = finding.get("source") or finding.get("source_domain")
            if isinstance(source, str) and source.strip():
                entry["source"] = source.strip()
            compact.append(entry)
            if len(compact) >= limit:
                break
        return compact

    def _compact_recalled_memory_summary(
        self,
        historical_recall: dict[str, Any],
    ) -> dict[str, Any]:
        coverage = historical_recall.get("coverage")
        if not isinstance(coverage, dict):
            return {}
        if not bool(coverage.get("can_claim_total")):
            return {}

        summary: dict[str, Any] = {
            "coverage_kind": str(coverage.get("kind") or "unknown"),
            "can_claim_total": True,
        }
        total_count = coverage.get("total_count")
        if isinstance(total_count, (int, float)):
            summary["total_count"] = int(total_count)

        structured_results = historical_recall.get("structured_results")
        if isinstance(structured_results, list) and structured_results:
            first = structured_results[0]
            if isinstance(first, dict):
                domain = str(first.get("domain") or "").strip()
                if domain:
                    summary["domain"] = domain
                structured_summary = first.get("summary")
                if "total_count" not in summary and isinstance(structured_summary, dict):
                    for key in ("event_count", "session_count"):
                        count = structured_summary.get(key)
                        if isinstance(count, (int, float)):
                            summary["total_count"] = int(count)
                            break
        return summary

    def _merge_assistant_message_payload(
        self,
        base_payload: dict[str, Any] | None,
        incoming_payload: dict[str, Any] | None,
    ) -> dict[str, Any]:
        merged: dict[str, Any] = normalize_asset_ref_payload(base_payload)
        if not incoming_payload:
            return merged
        for key, value in normalize_asset_ref_payload(incoming_payload).items():
            if key == "attachments":
                continue
            if isinstance(value, list):
                normalized_items = [
                    dict(item) if isinstance(item, dict) else item for item in value
                ]
                existing = merged.get(key)
                if isinstance(existing, list):
                    merged[key] = [*existing, *normalized_items]
                else:
                    merged[key] = normalized_items
                continue
            merged[key] = value
        return merged

    def _classify_final_failure(
        self,
        tool_failures: list[dict[str, Any]],
        all_tools_failed: bool,
    ) -> str:
        if tool_failures and all(
            item.get("error_code") == "AMBIGUOUS_SCOPE" for item in tool_failures
        ):
            return "AMBIGUOUS_SCOPE"
        if tool_failures and all(
            item.get("error_code") == "INVALID_PARAMETERS" for item in tool_failures
        ):
            return "INVALID_TOOL_CALL"
        if all_tools_failed and tool_failures:
            return "ALL_TOOLS_FAILED"
        return "EMPTY_FINAL_RESPONSE"

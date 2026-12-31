"""Evidence-driven completion gate for the unified agent loop."""

from __future__ import annotations

from dataclasses import replace

from .action_receipts import action_coverage
from .instructions import RunInstructions
from .completion_policy import CompletionPolicy
from .plan_evidence import PlanEvidence
from .contracts import CompletionDecision, CompletionOutcome, EvidenceRef
from .evidence import (
    ToolExecutionEvidence,
    failed_validation_evidence,
    has_inline_file_validation,
    has_inline_validation,
    inconclusive_validation_evidence,
    successful_validation_evidence,
    text_evidence_ref,
    unresolved_validations,
    validation_check_passed,
    validation_checks,
)
from magi.control.run_plan import (
    FINAL_RESPONSE_EVIDENCE_REF,
    USER_INPUT_EVIDENCE_REF,
    PlanStatus,
    RunPlan,
    TodoStatus,
)


_EMPTY = RunInstructions("")


class CompletionGate:
    """Decide whether a proposed final response is supported by run evidence."""

    def evaluate(
        self,
        *,
        policy: CompletionPolicy,
        evidence: list[ToolExecutionEvidence],
        repair_iterations: int,
        run_plan: RunPlan | None = None,
        instructions: RunInstructions = _EMPTY,
        final_response: str = "",
        allow_repair: bool = True,
    ) -> CompletionDecision:
        decision = self._evaluate_evidence(
            evidence=evidence, run_plan=run_plan, instructions=instructions, final_response=final_response,
        )
        if decision.repairable and (not allow_repair or repair_iterations >= policy.max_repair_iterations):
            return replace(decision, outcome=CompletionOutcome.REPAIR_EXHAUSTED, reasoning_helpful=False)
        return decision

    @staticmethod
    def _evaluate_evidence(
        *,
        evidence: list[ToolExecutionEvidence],
        run_plan: RunPlan | None,
        instructions: RunInstructions,
        final_response: str,
    ) -> CompletionDecision:
        text_refs = tuple(
            text_evidence_ref(reference, text)
            for reference, text in (
                (USER_INPUT_EVIDENCE_REF, instructions.text),
                (FINAL_RESPONSE_EVIDENCE_REF, final_response),
            ) if text.strip()
        )
        refs = (*tuple(item.to_ref() for item in evidence), *text_refs)
        if any(item.uncertain for item in evidence):
            return CompletionDecision(
                outcome=CompletionOutcome.BLOCKED,
                reason_code="uncertain_effect",
                observations=(
                    "An external effect has an uncertain outcome and must be reconciled before completion.",
                ),
                evidence_refs=refs,
            )

        if any(item.failed_after_commit for item in evidence):
            return CompletionDecision(
                outcome=CompletionOutcome.BLOCKED,
                reason_code="failed_after_commit",
                observations=("A tool made changes before failing. Reconcile those changes before continuing.",),
                evidence_refs=refs,
            )

        pending_jobs = _pending_shell_jobs(evidence)
        if pending_jobs:
            return CompletionDecision(
                outcome=CompletionOutcome.CONTINUE,
                reason_code="shell_job_pending",
                observations=(
                    "A foreground command is still running. Use shell_job to wait for its result, "
                    "or explicitly stop it before reporting a final outcome. Job IDs: "
                    + ", ".join(sorted(pending_jobs)),
                ),
                evidence_refs=refs,
            )

        failed_effect_jobs = {
            item.result["job_id"] for item in evidence
            if _mutating_effect(item, evidence)
            and any(_failed_shell_job(other) for other in _later_shell_observations(item, evidence))
        }
        if failed_effect_jobs:
            return CompletionDecision(
                outcome=CompletionOutcome.BLOCKED,
                reason_code="uncertain_effect",
                observations=(
                    "A shell job failed without a reliable exit result. Reconcile its possible "
                    "state changes before claiming completion. Job IDs: "
                    + ", ".join(sorted(failed_effect_jobs)),
                ),
                evidence_refs=refs,
            )

        plan_decision = _evaluate_required_plan(
            run_plan,
            evidence=evidence,
            refs=refs,
            text_refs={item.evidence_id for item in text_refs},
        )
        if plan_decision is not None:
            return plan_decision

        guarded_effects = [
            item for item in evidence
            if _mutating_effect(item, evidence)
            and item.effect_class in {"local_write", "unknown"}
            and not _confirmed_shell_effect(item, evidence)
        ]
        if any(item.effect_class == "unknown" for item in guarded_effects):
            return CompletionDecision(
                outcome=CompletionOutcome.BLOCKED,
                reason_code="unverified_effect",
                observations=(
                    "This operation has no trusted outcome contract. Reconcile its effect at its source before retrying.",
                ),
                evidence_refs=refs,
            )
        # A command exit needs no invented file check, but an actual failed check
        # after a mutation remains actionable evidence.
        validation_scopes = _validation_scopes(evidence)
        failed_validation = failed_validation_evidence(evidence)
        successful_validation = successful_validation_evidence(evidence)
        inconclusive_validation = inconclusive_validation_evidence(evidence)
        if unresolved_validations(failed_validation, evidence, successful_validation, required_paths=validation_scopes):
            return CompletionDecision(
                outcome=CompletionOutcome.CONTINUE,
                reason_code="validation_failed",
                observations=(
                    "Validation failed. Inspect the validation evidence, repair the change, and validate again.",
                ),
                evidence_refs=refs,
                reasoning_helpful=True,
            )
        if unresolved_validations(inconclusive_validation, evidence, successful_validation, required_paths=validation_scopes):
            return CompletionDecision(
                outcome=CompletionOutcome.CONTINUE,
                reason_code="validation_inconclusive",
                observations=(
                    "Validation checked no targets, skipped a target, timed out, or lacked content identity. Verify every affected target with a supported check.",
                ),
                evidence_refs=refs,
            )

        last_guarded_effect_index = max(
            (index for index, item in enumerate(evidence) if item in guarded_effects),
            default=-1,
        )
        validation_is_current = _effects_have_current_validation(
            evidence,
            guarded_effects,
            successful_validation,
        )
        if last_guarded_effect_index >= 0 and not validation_is_current:
            return CompletionDecision(
                outcome=CompletionOutcome.CONTINUE,
                reason_code="validation_required",
                observations=(
                    "The run changed state or used an unknown-effect capability. Run an appropriate verification step after the latest effect before presenting a final answer.",
                ),
                evidence_refs=refs,
            )

        actions = action_coverage(instructions, evidence, reply=final_response)
        if gap := actions.gap:
            read_scope = gap in {"tasks_only", "history"}
            return CompletionDecision(
                outcome=CompletionOutcome.BLOCKED,
                actions=actions,
                reason_code="insufficient_read_scope" if read_scope else "missing_action_receipt",
                observations=(
                    "The available record scope does not support this conclusion."
                    if read_scope else "No matching confirmed action receipt was available.",
                ),
                evidence_refs=refs,
            )

        return CompletionDecision(
            outcome=CompletionOutcome.COMPLETE,
            actions=actions,
            reason_code="evidence_satisfied",
            evidence_refs=refs,
        )


__all__ = ["CompletionGate"]


def _completed_command(item: ToolExecutionEvidence) -> bool:
    """Accept an actual shell exit receipt, without claiming file integrity."""
    if item.tool_name not in {"bash", "powershell", "shell_job"} or not isinstance(item.result, dict):
        return False
    if item.tool_name == "shell_job" and (
        item.result.get("shell_tool") not in {"bash", "powershell"}
        or item.result.get("status") != "completed"
    ):
        return False
    code = item.result.get("return_code")
    return (
        item.success
        and item.result.get("status") not in {"starting", "running", "cancelled", "failed"}
        and isinstance(code, int) and not isinstance(code, bool)
        and item.result.get("command_succeeded") is (code == 0)
        and item.result.get("timed_out") is False
    )


def _confirmed_shell_control(item: ToolExecutionEvidence) -> bool:
    if not item.success or not isinstance(item.result, dict) or not item.result.get("job_id"):
        return False
    if item.tool_name in {"bash", "powershell"}:
        return item.result.get("background_requested") is True and item.result.get("status") == "running"
    return (
        item.tool_name == "shell_job" and item.result.get("shell_tool") in {"bash", "powershell"}
        and item.result.get("action") == "stop" and item.result.get("status") == "cancelled"
        and item.result.get("stopped") is True
    )


def _pending_shell_jobs(evidence: list[ToolExecutionEvidence]) -> set[str]:
    pending: dict[str, str] = {}
    for item in evidence:
        if not isinstance(item.result, dict):
            continue
        job_id = item.result.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            continue
        if item.success and item.tool_name in {"bash", "powershell"} and item.result.get("status") in {"starting", "running"}:
            if not _confirmed_shell_control(item):
                pending[job_id] = item.tool_name
        elif item.tool_name == "shell_job" and pending.get(job_id) == item.result.get("shell_tool"):
            if _completed_command(item) or _confirmed_shell_control(item) or _failed_shell_job(item):
                pending.pop(job_id)
    return set(pending)


def _confirmed_shell_effect(item: ToolExecutionEvidence, evidence: list[ToolExecutionEvidence]) -> bool:
    if _completed_command(item) or _confirmed_shell_control(item):
        return True
    return any(
        _completed_command(other) or _confirmed_shell_control(other)
        for other in _later_shell_observations(item, evidence)
    )


def _failed_shell_job(item: ToolExecutionEvidence) -> bool:
    return (
        item.tool_name == "shell_job" and isinstance(item.result, dict)
        and item.result.get("status") == "failed"
    )


def _later_shell_observations(
    item: ToolExecutionEvidence, evidence: list[ToolExecutionEvidence]
) -> list[ToolExecutionEvidence]:
    if (
        item.tool_name not in {"bash", "powershell"} or not isinstance(item.result, dict)
        or not isinstance(item.result.get("job_id"), str) or not item.result["job_id"]
        or item.result.get("status") not in {"starting", "running"}
    ):
        return []
    return [
        other for other in evidence[evidence.index(item) + 1 :]
        if other.tool_name == "shell_job" and isinstance(other.result, dict)
        and other.result.get("job_id") == item.result["job_id"]
        and other.result.get("shell_tool") == item.tool_name
    ]


def _rollback_without_changes(item: ToolExecutionEvidence) -> bool:
    return (
        item.tool_name == "file_rollback" and isinstance(item.result, dict)
        and (item.result.get("dry_run") is True or item.result.get("restored") == [])
    )


def _mutating_effect(item: ToolExecutionEvidence, evidence: list[ToolExecutionEvidence]) -> bool:
    if not item.success or _rollback_without_changes(item):
        return False
    if item.tool_name == "shell_job":
        if not (_completed_command(item) or _confirmed_shell_control(item)):
            return False
        return any(
            other.success and other.tool_name == item.result.get("shell_tool")
            and other.effect_class in {"local_write", "unknown"}
            and isinstance(other.result, dict)
            and other.result.get("job_id") == item.result.get("job_id")
            and other.result.get("risk_level") != "read_only"
            for other in evidence
        )
    if item.tool_name in {"bash", "powershell"} and isinstance(item.result, dict):
        if item.result.get("risk_level") == "read_only":
            return False
    return item.effect_class in {"local_write", "unknown"}


def _has_later_mutation(evidence: list[ToolExecutionEvidence], start: int, end: int, path: str) -> bool:
    for item in evidence[start + 1 : end]:
        if not _mutating_effect(item, evidence):
            continue
        targets = item.result.get("validation_targets") if isinstance(item.result, dict) else None
        if targets is None or targets == []:
            return True
        if isinstance(targets, list) and any(
            isinstance(target, dict) and target.get("path") == path for target in targets
        ):
            return True
    return False


def _validation_scopes(evidence: list[ToolExecutionEvidence]) -> dict[str, set[str] | None]:
    """Own only declared targets; unscoped mutations conservatively cover all checks."""
    paths: set[str] | None = set()
    scopes = {}
    for item in evidence:
        if paths is not None and _mutating_effect(item, evidence):
            targets = item.result.get("validation_targets") if isinstance(item.result, dict) else None
            if not isinstance(targets, list) or not targets or any(
                not isinstance(target, dict) or not isinstance(target.get("path"), str) or not target["path"]
                for target in targets
            ):
                paths = None
            else:
                paths.update(target["path"] for target in targets)
        scopes[item.evidence_id] = None if paths is None else set(paths)
    return scopes


def _effects_have_current_validation(
    evidence: list[ToolExecutionEvidence],
    guarded_effects: list[ToolExecutionEvidence],
    successful_validation: list[ToolExecutionEvidence],
) -> bool:
    targets: dict[str, tuple[int, dict]] = {}
    for index, item in enumerate(evidence):
        if item not in guarded_effects:
            continue
        declared = item.result.get("validation_targets") if isinstance(item.result, dict) else None
        if not isinstance(declared, list) or not declared:
            return False
        for target in declared:
            if not isinstance(target, dict) or not target.get("path"):
                return False
            targets[str(target["path"])] = (index, target)
    checks = [
        (index, row)
        for index, item in enumerate(evidence)
        if item in successful_validation
        for row in validation_checks(item)
        if validation_check_passed(row)
    ]
    # A completed command may still alter a file declared by an earlier write.
    last_command = max(
        (
            index for index, item in enumerate(evidence)
            if _mutating_effect(item, evidence)
            and (_completed_command(item) or _confirmed_shell_control(item))
        ),
        default=-1,
    )
    return all(
        any(
            row.get("path") == path
            and (
                (
                    target.get("expected_state") == "saved"
                    and row.get("verifier") == "settings.readback"
                    and row.get("matched") is True
                    and index == effect_index
                    and has_inline_validation(evidence[index])
                )
                or (
                    target.get("content_sha256") is not None
                    and row.get("content_sha256") is not None
                    and (
                        row.get("content_sha256") == target["content_sha256"]
                        or _has_later_mutation(evidence, effect_index, index, path)
                    )
                    and index > last_command
                    and (
                        index > effect_index
                        or (index == effect_index and has_inline_file_validation(evidence[index]))
                    )
                )
                or (
                    row.get("check_kind") == "absence"
                    and index > max(effect_index, last_command)
                    and _has_later_mutation(evidence, effect_index, index, path)
                )
            )
            for index, row in checks
        )
        for path, (effect_index, target) in targets.items()
    )


def _evaluate_required_plan(
    plan: RunPlan | None,
    *,
    evidence: list[ToolExecutionEvidence],
    refs: tuple[EvidenceRef, ...],
    text_refs: set[str],
) -> CompletionDecision | None:
    if plan is None or not plan.required:
        return None
    if plan.status in {PlanStatus.BLOCKED, PlanStatus.CANCELLED}:
        return CompletionDecision(
            outcome=CompletionOutcome.BLOCKED,
            reason_code=f"plan_{plan.status.value}",
            observations=(f"Required plan is {plan.status.value}.",),
            evidence_refs=refs,
        )

    incomplete = [
        item for item in plan.items if item.required and item.status is not TodoStatus.COMPLETED
    ]
    if incomplete:
        return CompletionDecision(
            outcome=CompletionOutcome.CONTINUE,
            reason_code="required_plan_incomplete",
            observations=(
                "Complete or explicitly block every required plan item before finishing.",
            ),
            evidence_refs=refs,
        )

    verify_item = PlanEvidence(tuple(evidence), frozenset(text_refs))
    ungrounded = [
        item.id
        for item in plan.items
        if item.required
        and item.status is TodoStatus.COMPLETED
        and not verify_item(item.content, item.evidence_refs)
    ]
    if ungrounded:
        return CompletionDecision(
            outcome=CompletionOutcome.CONTINUE,
            reason_code="todo_evidence_missing",
            observations=(
                "Attach a tool evidence_ref, user_input, or final_response from this run to every completed required todo.",
            ),
            evidence_refs=refs,
        )
    return None

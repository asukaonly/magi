from __future__ import annotations

import pytest

from magi.agent.execution.completion_gate import CompletionGate
from magi.agent.execution.completion_policy import CompletionPolicy
from magi.agent.execution.contracts import CompletionOutcome
from magi.agent.execution.evidence import ToolExecutionEvidence
from magi.agent.execution.instructions import RunInstructions
from magi.control.run_plan import apply_plan_mutation


def _validation(
    path: str, status: str = "pass", *, verifier: str = "py_compile", digest: str = "a"
):
    return ToolExecutionEvidence(
        tool_name="verify",
        success=True,
        effect_class="read_only",
        replay_policy="read_only",
        result={
            "summary": {status: 1},
            "results": [
                {
                    "path": path,
                    "status": status,
                    "verifier": verifier,
                    "content_sha256": digest * 64,
                }
            ],
        },
    )


def _write(path: str, digest: str = "a"):
    return ToolExecutionEvidence(
        tool_name="file_write",
        success=True,
        effect_class="local_write",
        replay_policy="reconcilable",
        result={"validation_targets": [{"path": path, "content_sha256": digest * 64}]},
    )


def _evaluate(evidence):
    return CompletionGate().evaluate(
        policy=CompletionPolicy(), evidence=evidence, repair_iterations=0
    )


@pytest.mark.parametrize("count", [0, 1, 2, 3])
def test_repair_limits_do_not_change_verification_authority(count: int) -> None:
    from dataclasses import replace

    policy = CompletionPolicy(max_repair_iterations=count)
    imitation = replace(_validation("a.py"), tool_name="report")
    decision = CompletionGate().evaluate(
        policy=policy, evidence=[_write("a.py"), imitation], repair_iterations=count,
    )
    assert decision.outcome is CompletionOutcome.REPAIR_EXHAUSTED
    assert decision.reason_code == "validation_required"
    assert not decision.repairable
    verified = CompletionGate().evaluate(
        policy=policy, evidence=[_write("a.py"), _validation("a.py")], repair_iterations=count,
    )
    assert verified.complete


@pytest.mark.parametrize(
    "result",
    [
        None,
        {},
        {"summary": {"pass": 0}, "results": []},
        {"summary": {"pass": 1}, "results": [{"status": "pass"}]},
    ],
)
def test_empty_or_unidentified_validation_is_inconclusive(result) -> None:
    validation = ToolExecutionEvidence(
        tool_name="verify",
        success=True,
        effect_class="read_only",
        replay_policy="read_only",
        result=result,
    )
    assert _evaluate([_write("a.py"), validation]).reason_code == "validation_inconclusive"


@pytest.mark.parametrize(
    "later", [_validation("b.py"), _validation("a.py", verifier="other_check")]
)
def test_unrelated_success_cannot_clear_failed_check(later) -> None:
    assert _evaluate([_write("a.py"), _validation("a.py", "fail"), later]).reason_code == "validation_failed"


def test_failures_are_resolved_per_target_across_separate_calls() -> None:
    evidence = [_write("a.py"), _write("b.py"), _validation("a.py", "fail"), _validation("b.py", "fail"), _validation("b.py")]
    assert _evaluate(evidence).reason_code == "validation_failed"
    assert _evaluate([*evidence, _validation("a.py")]).outcome is CompletionOutcome.COMPLETE


def test_timeout_cannot_erase_a_failed_check() -> None:
    assert (
        _evaluate([_write("a.py"), _validation("a.py", "fail"), _validation("a.py", "timeout")]).reason_code
        == "validation_failed"
    )


def test_unknown_verifier_can_be_replaced_by_real_check_of_same_path() -> None:
    evidence = [_write("a.py"), _validation("a.py", "skipped", verifier="(none)")]
    assert _evaluate([*evidence, _validation("b.py")]).reason_code == "validation_inconclusive"
    assert _evaluate([*evidence, _validation("a.py")]).outcome is CompletionOutcome.COMPLETE


def test_validation_must_cover_every_latest_written_content_version() -> None:
    evidence = [_write("a.py"), _validation("a.py"), _write("b.py"), _validation("b.py")]
    assert _evaluate(evidence).outcome is CompletionOutcome.COMPLETE
    evidence.append(_write("a.py", "b"))
    assert _evaluate([*evidence, _validation("b.py")]).reason_code == "validation_required"
    assert _evaluate([*evidence, _validation("a.py")]).reason_code == "validation_required"
    assert (
        _evaluate([*evidence, _validation("a.py", digest="b")]).outcome
        is CompletionOutcome.COMPLETE
    )


def test_validation_of_other_file_cannot_cover_a_write() -> None:
    assert _evaluate([_write("a.py"), _validation("b.py")]).reason_code == "validation_required"


def test_unidentified_pass_cannot_be_repaired_by_another_target() -> None:
    unidentified = ToolExecutionEvidence(
        tool_name="verify", success=True, effect_class="read_only", replay_policy="read_only",
        result={"results": [{"path": "a.py", "status": "pass", "verifier": "py_compile"}]},
    )
    assert _evaluate([_write("a.py"), unidentified, _validation("b.py")]).reason_code == "validation_inconclusive"
    assert _evaluate([_write("a.py"), unidentified, _validation("a.py")]).outcome is CompletionOutcome.COMPLETE


def test_unknown_effect_cannot_be_cleared_by_rechecking_declared_files() -> None:
    unknown = ToolExecutionEvidence(
        tool_name="bash", success=True, effect_class="unknown", replay_policy="unknown",
    )
    evidence = [_write("a.py"), _validation("a.py"), unknown, _validation("b.py")]
    assert _evaluate(evidence).reason_code == "unverified_effect"
    assert _evaluate([*evidence, _validation("a.py")]).outcome is CompletionOutcome.BLOCKED


def test_no_target_verification_after_unknown_effect_cannot_complete() -> None:
    effect = ToolExecutionEvidence(
        tool_name="bash", success=True, effect_class="unknown", replay_policy="unknown"
    )
    empty = ToolExecutionEvidence(
        tool_name="verify",
        success=True,
        effect_class="read_only",
        replay_policy="read_only",
        result={"summary": {"pass": 0, "fail": 0, "skipped": 0, "timeout": 0}, "results": []},
    )
    assert _evaluate([effect, empty]).reason_code == "unverified_effect"
    assert _evaluate([effect, empty, _validation("a.py")]).outcome is CompletionOutcome.BLOCKED


def test_chat_without_effects_completes() -> None:
    decision = CompletionGate().evaluate(
        policy=CompletionPolicy(),
        evidence=[],
        repair_iterations=0,
    )

    assert decision.outcome is CompletionOutcome.COMPLETE
    assert decision.reason_code == "evidence_satisfied"


@pytest.mark.parametrize("status", ["fail", "skipped", "timeout"])
def test_read_only_diagnostic_can_report_unsuccessful_checks(status) -> None:
    decision = _evaluate([_validation("a.py", status)])
    assert decision.outcome is CompletionOutcome.COMPLETE


@pytest.mark.parametrize("code", [0, 1])
def test_normal_command_exit_can_be_reported_without_file_verification(code) -> None:
    command = ToolExecutionEvidence(
        tool_name="bash", success=True, effect_class="unknown", replay_policy="unknown",
        result={"return_code": code, "command_succeeded": code == 0, "timed_out": False},
    )
    assert _evaluate([command]).outcome is CompletionOutcome.COMPLETE
    assert _evaluate([_write("a.py"), _validation("a.py"), command]).reason_code == "validation_required"
    assert _evaluate([_write("a.py"), command, _validation("a.py")]).outcome is CompletionOutcome.COMPLETE


@pytest.mark.parametrize("tool,result", [
    ("plugin", {"return_code": 0, "command_succeeded": True, "timed_out": False}),
    ("bash", {"return_code": 0, "command_succeeded": True, "timed_out": True}),
    ("bash", {"return_code": 1, "command_succeeded": True, "timed_out": False}),
    ("bash", {"return_code": False, "command_succeeded": True, "timed_out": False}),
    ("bash", {"status": "running"}),
])
def test_unknown_effect_without_trusted_terminal_receipt_still_requires_validation(tool, result) -> None:
    command = ToolExecutionEvidence(
        tool_name=tool, success=True, effect_class="unknown", replay_policy="unknown", result=result,
    )
    assert _evaluate([command]).reason_code == "unverified_effect"


def test_local_write_requires_validation() -> None:
    decision = CompletionGate().evaluate(
        policy=CompletionPolicy(),
        evidence=[
            ToolExecutionEvidence(
                tool_name="file_edit",
                success=True,
                effect_class="local_write",
                replay_policy="reconcilable",
            )
        ],
        repair_iterations=0,
    )

    assert decision.outcome is CompletionOutcome.CONTINUE
    assert decision.reason_code == "validation_required"
    assert decision.repairable is True
    assert decision.reasoning_helpful is False


def test_only_a_declared_local_target_can_be_verified() -> None:
    anonymous = ToolExecutionEvidence("file_edit", True, "local_write", "reconcilable")
    assert _evaluate([anonymous, _validation("a.py")]).reason_code == "validation_required"
    assert _evaluate([_write("a.py"), _validation("a.py")]).complete


def test_unknown_capability_cannot_supply_its_own_filesystem_escape_hatch():
    effect = ToolExecutionEvidence(
        "mcp__demo__mutate", True, "unknown", "unknown",
        result={"validation_targets": [{"path": "a.py", "content_sha256": "a" * 64}]},
    )
    decision = _evaluate([effect, _validation("a.py")])
    assert decision.reason_code == "unverified_effect" and not decision.repairable


@pytest.mark.parametrize(
    "status,reason_code,reasoning_helpful",
    [
        pytest.param("fail", "validation_failed", True, id="failed-needs-reasoning"),
        pytest.param("timeout", "validation_inconclusive", False, id="timeout-retry"),
    ],
)
def test_unsuccessful_validation_requests_repair(status, reason_code, reasoning_helpful) -> None:
    decision = CompletionGate().evaluate(
        policy=CompletionPolicy(),
        evidence=[
            _write("/workspace/a.py"),
            ToolExecutionEvidence(
                tool_name="verify",
                success=True,
                effect_class="read_only",
                replay_policy="read_only",
                result={
                    "summary": {
                        "pass": 0,
                        "fail": int(status == "fail"),
                        "skipped": 0,
                        "timeout": int(status == "timeout"),
                    },
                    "results": [
                        {
                            "status": status,
                            "path": "/workspace/a.py",
                            "verifier": "py_compile",
                            "content_sha256": "a" * 64,
                        }
                    ],
                },
            )
        ],
        repair_iterations=0,
    )

    assert decision.outcome is CompletionOutcome.CONTINUE
    assert decision.reason_code == reason_code
    assert decision.reasoning_helpful is reasoning_helpful


def test_skipped_validation_does_not_satisfy_local_write_requirement() -> None:
    decision = CompletionGate().evaluate(
        policy=CompletionPolicy(),
        evidence=[
            ToolExecutionEvidence(
                tool_name="file_edit",
                success=True,
                effect_class="local_write",
                replay_policy="reconcilable",
            ),
            ToolExecutionEvidence(
                tool_name="verify",
                success=True,
                effect_class="read_only",
                replay_policy="read_only",
                result={
                    "summary": {"pass": 0, "fail": 0, "skipped": 1, "timeout": 0},
                    "results": [
                        {
                            "status": "skipped",
                            "path": "/workspace/a.py",
                            "verifier": "py_compile",
                            "content_sha256": "a" * 64,
                        }
                    ],
                },
            ),
        ],
        repair_iterations=0,
    )

    assert decision.outcome is CompletionOutcome.CONTINUE
    assert decision.reason_code == "validation_inconclusive"
    assert decision.reasoning_helpful is False


def test_uncertain_effect_blocks_without_retry() -> None:
    decision = CompletionGate().evaluate(
        policy=CompletionPolicy(),
        evidence=[
            ToolExecutionEvidence(
                tool_name="send_message",
                success=False,
                effect_class="external_write",
                replay_policy="non_idempotent",
                error_code="TOOL_EFFECT_UNCERTAIN",
            )
        ],
        repair_iterations=0,
    )

    assert decision.outcome is CompletionOutcome.BLOCKED
    assert decision.reason_code == "uncertain_effect"
    assert decision.reasoning_helpful is False


def test_repair_budget_is_terminal() -> None:
    decision = CompletionGate().evaluate(
        policy=CompletionPolicy(max_repair_iterations=1),
        evidence=[
            ToolExecutionEvidence(
                tool_name="file_write",
                success=True,
                effect_class="local_write",
                replay_policy="reconcilable",
            )
        ],
        repair_iterations=1,
    )

    assert decision.outcome is CompletionOutcome.REPAIR_EXHAUSTED
    assert decision.reason_code == "validation_required"
    assert not decision.repairable


def test_required_plan_blocks_completion_while_todo_is_pending() -> None:
    plan = apply_plan_mutation(
        None,
        session_id="session-1",
        run_id="run-1",
        plan_id=None,
        expected_version=0,
        required=True,
        status=None,
        item_mutations=[{"content": "Verify behavior", "proof": "tool", "target": "verify"}],
    )

    decision = CompletionGate().evaluate(
        policy=CompletionPolicy(),
        evidence=[],
        repair_iterations=0,
        run_plan=plan,
    )

    assert decision.outcome is CompletionOutcome.CONTINUE
    assert decision.reason_code == "required_plan_incomplete"


def test_completed_required_todo_must_reference_current_run_evidence() -> None:
    evidence = ToolExecutionEvidence(
        evidence_id="evidence-1",
        tool_name="verify",
        success=True,
        effect_class="read_only",
        replay_policy="read_only",
        result={
            "summary": {"pass": 1},
            "results": [
                {
                    "status": "pass",
                    "path": "/workspace/a.py",
                    "verifier": "py_compile",
                    "content_sha256": "a" * 64,
                }
            ],
        },
    )
    plan = apply_plan_mutation(
        None,
        session_id="session-1",
        run_id="run-1",
        plan_id=None,
        expected_version=0,
        required=True,
        status=None,
        item_mutations=[
            {
                "content": "Verify behavior", "proof": "tool", "target": "verify",
                "status": "completed",
                "evidence_refs": ["different-run"],
            }
        ],
    )
    rejected = CompletionGate().evaluate(
        policy=CompletionPolicy(),
        evidence=[evidence],
        repair_iterations=0,
        run_plan=plan,
    )
    assert rejected.reason_code == "todo_evidence_missing"

    grounded = apply_plan_mutation(
        None,
        session_id="session-1",
        run_id="run-1",
        plan_id=None,
        expected_version=0,
        required=True,
        status=None,
        item_mutations=[
            {
                "content": "Verify behavior", "proof": "tool", "target": "verify",
                "status": "completed",
                "evidence_refs": ["evidence-1"],
            }
        ],
    )
    accepted = CompletionGate().evaluate(
        policy=CompletionPolicy(),
        evidence=[evidence],
        repair_iterations=0,
        run_plan=grounded,
    )
    assert accepted.outcome is CompletionOutcome.COMPLETE


@pytest.mark.parametrize("ref", ["todo-evidence", "failed-evidence"])
def test_plan_completion_rejects_failed_and_governance_only_evidence(ref) -> None:
    plan = apply_plan_mutation(
        None,
        session_id="session-1",
        run_id="run-1",
        plan_id=None,
        expected_version=0,
        required=True,
        status=None,
        item_mutations=[
            {
                "content": "Make the requested change", "proof": "save", "target": "a",
                "status": "completed",
                "evidence_refs": [ref],
            }
        ],
    )
    decision = CompletionGate().evaluate(
        policy=CompletionPolicy(),
        evidence=[
            ToolExecutionEvidence(
                evidence_id="todo-evidence",
                tool_name="todo_write",
                success=True,
                effect_class="external_write",
                replay_policy="reconcilable",
            ),
            ToolExecutionEvidence(
                evidence_id="failed-evidence",
                tool_name="file_edit",
                success=False,
                effect_class="local_write",
                replay_policy="reconcilable",
            ),
        ],
        repair_iterations=0,
        run_plan=plan,
    )

    assert decision.outcome is CompletionOutcome.BLOCKED
    assert decision.reason_code == "todo_evidence_missing"


@pytest.mark.parametrize("reference", ["user_input", "final_response"])
def test_text_plan_can_reference_actual_current_input_or_answer(reference):
    plan = apply_plan_mutation(
        None, session_id="session-1", run_id="run-1", plan_id=None,
        expected_version=0, required=True, status=None,
        item_mutations=[{"content": "Explain the supplied text", "proof": reference, "status": "completed"}],
    )
    gate = CompletionGate()
    arguments = dict(policy=CompletionPolicy(), repair_iterations=0, run_plan=plan)
    assert gate.evaluate(**arguments, evidence=[]).reason_code == "todo_evidence_missing"

    def evaluate(text, evidence):
        return gate.evaluate(
            **arguments, evidence=evidence,
            instructions=RunInstructions(text if reference == "user_input" else ""),
            final_response=text if reference == "final_response" else "",
        )

    accepted = evaluate("A text deliverable grounded in this run.", [])
    assert accepted.outcome is CompletionOutcome.COMPLETE
    assert accepted.evidence_refs[-1].evidence_id == reference
    assert accepted.evidence_refs[-1].payload_digest
    assert evaluate("I wrote the file.", [_write("a.py")]).reason_code == "validation_required"
    quote = evaluate("I wrote the file.", [])
    assert quote.outcome is CompletionOutcome.COMPLETE
    assert [ref.kind for ref in quote.evidence_refs] == [reference]


def _shell_job(tool="bash", *, job_id="job-1", status="running", background=False, action=None, code=None, risk="mutating"):
    result = {
        "job_id": job_id, "shell_tool": "bash", "status": status,
        "background_requested": background, "return_code": code,
        "command_succeeded": code == 0, "timed_out": False, "risk_level": risk,
    }
    if action:
        result["action"] = action
    if action == "stop" and status == "cancelled":
        result["stopped"] = True
    return ToolExecutionEvidence(
        tool_name=tool, success=True, effect_class="unknown" if tool == "bash" else "read_only",
        replay_policy="unknown", result=result,
    )


def test_foreground_job_requires_matching_terminal_observation_not_file_check():
    pending = _shell_job()
    assert _evaluate([pending, _validation("a.py")]).reason_code == "shell_job_pending"
    assert _evaluate([pending, _shell_job("shell_job", job_id="other", status="completed", code=0)]).reason_code == "shell_job_pending"
    assert _evaluate([pending, _shell_job("shell_job", status="cancelled")]).reason_code == "shell_job_pending"
    assert _evaluate([pending, _shell_job("shell_job", status="completed", code=1)]).outcome is CompletionOutcome.COMPLETE


def test_explicit_background_start_and_stop_are_observable_completed_goals():
    assert _evaluate([_shell_job(background=True)]).outcome is CompletionOutcome.COMPLETE
    stopped = _shell_job("shell_job", action="stop", status="cancelled")
    assert _evaluate([_shell_job(), stopped]).outcome is CompletionOutcome.COMPLETE
    assert _evaluate([_write("a.py"), _shell_job(), _validation("a.py"), stopped]).reason_code == "validation_required"
    assert _evaluate([_write("a.py"), _shell_job(), stopped, _validation("a.py")]).outcome is CompletionOutcome.COMPLETE


def test_formatter_can_replace_written_version_only_with_stable_validation_after_exit():
    start = _shell_job()
    finished = _shell_job("shell_job", status="completed", code=0)
    assert _evaluate([_write("a.py"), start, _validation("a.py", digest="b"), finished]).reason_code == "validation_required"
    assert _evaluate([_write("a.py"), start, finished, _validation("a.py", digest="b")]).outcome is CompletionOutcome.COMPLETE
    assert _evaluate([_write("a.py"), _validation("a.py", digest="b")]).reason_code == "validation_required"
    read_only = _shell_job(status="completed", code=0, risk="read_only")
    assert _evaluate([_write("a.py"), read_only, _validation("a.py", digest="b")]).reason_code == "validation_required"
    assert _evaluate([_write("a.py"), _validation("a.py"), read_only]).outcome is CompletionOutcome.COMPLETE


@pytest.mark.parametrize("status,reason", [("fail", "validation_failed"), ("skipped", "validation_inconclusive")])
def test_known_command_exit_does_not_hide_failed_post_mutation_validation(status, reason):
    command = _shell_job(status="completed", code=0)
    assert _evaluate([command, _validation("a.py", status)]).reason_code == reason
    assert _evaluate([_shell_job(status="completed", code=0, risk="read_only"), _validation("a.py", status)]).outcome is CompletionOutcome.COMPLETE


def test_malformed_mutation_targets_cannot_replace_a_written_version():
    malformed = ToolExecutionEvidence(
        tool_name="plugin", success=True, effect_class="unknown", replay_policy="unknown",
        result={"validation_targets": 42},
    )
    assert _evaluate([_write("a.py"), malformed, _validation("a.py", digest="b")]).reason_code == "unverified_effect"


def test_long_read_only_command_does_not_introduce_mutation_obligations():
    start = _shell_job(risk="read_only")
    finished = _shell_job("shell_job", status="completed", code=0, risk="read_only")
    assert _evaluate([start, finished, _validation("a.py", "fail")]).outcome is CompletionOutcome.COMPLETE
    assert _evaluate([_write("a.py"), start, finished, _validation("a.py", digest="b")]).reason_code == "validation_required"

@pytest.mark.parametrize("status,reason", [
    ("fail", "validation_failed"),
    ("skipped", "validation_inconclusive"),
    (None, "validation_required"),
])
@pytest.mark.parametrize("finalizing", [True, False])
def test_blocked_repairs_retain_the_exact_check_and_never_offer_escalation(status, reason, finalizing):
    evidence = [_write("a.py")]
    if status:
        evidence.append(_validation("a.py", status))
    gate = CompletionGate()
    policy = CompletionPolicy(max_repair_iterations=1)
    retry = gate.evaluate(policy=policy, evidence=evidence, repair_iterations=0)
    terminal = gate.evaluate(
        policy=policy, evidence=evidence, repair_iterations=0 if finalizing else 1,
        allow_repair=not finalizing,
    )
    assert retry.outcome is CompletionOutcome.CONTINUE
    assert retry.reason_code == terminal.reason_code == reason
    assert terminal.outcome is CompletionOutcome.REPAIR_EXHAUSTED
    assert not terminal.repairable and not terminal.reasoning_helpful
    assert terminal.to_dict()["outcome"] == "repair_exhausted"
    assert terminal.to_dict()["repairable"] is False


def test_budget_does_not_relabel_irreparable_effects_as_exhausted():
    effect = ToolExecutionEvidence(
        tool_name="external", effect_class="unknown", replay_policy="unknown", success=True,
    )
    decision = CompletionGate().evaluate(
        policy=CompletionPolicy(max_repair_iterations=0), evidence=[effect], repair_iterations=0,
        allow_repair=False,
    )
    assert decision.outcome is CompletionOutcome.BLOCKED
    assert decision.reason_code == "unverified_effect"

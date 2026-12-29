"""Parent-owned instruction coverage for child deliveries and later corrections."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
import json
from typing import Any

from ....utils.model_context_messages import ModelContextItemKind, build_runtime_message
from magi_plugin_sdk.workspace_paths import resolve_path_from_workspace
from ..action_binding import ActionReceipt
from magi.control.actions.requirements import requested_actions
from ..evidence import ToolExecutionEvidence


def child_payloads(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    children = data.get("children")
    if isinstance(children, list):
        return [item for item in children if isinstance(item, dict)]
    return [data]


def _assignments(evidence: Sequence[ToolExecutionEvidence]) -> dict[str, dict[str, Any]]:
    """Read host annotations from this parent only, including private checkpoints."""
    assigned: dict[str, dict[str, Any]] = {}
    for item in evidence:
        if item.tool_name == "agent":
            for child in child_payloads(item.result):
                identity = child.get("child_run_id")
                if isinstance(identity, str) and identity and "assigned_instruction_version" in child:
                    assigned.setdefault(identity, child)
    return assigned


def with_instruction_coverage(
    data: dict[str, Any], evidence: Sequence[ToolExecutionEvidence], *, launching: bool, version: int,
) -> dict[str, Any]:
    """Polling can observe completion but can never update the original assignment."""
    prior = _assignments(evidence)

    def annotate(child: dict[str, Any]) -> dict[str, Any]:
        identity = child.get("child_run_id")
        if not isinstance(identity, str) or not identity:
            return child
        previous = prior.get(identity)
        assigned = previous["assigned_instruction_version"] if previous else (version if launching else None)
        return {
            **child,
            "assigned_instruction_version": assigned,
            "parent_instruction_version": version,
            "requires_review": assigned != version,
        }

    if isinstance(data.get("children"), list):
        return {**data, "children": [annotate(row) for row in child_payloads(data)]}
    return annotate(data)


def requested_child_reads(
    reads: tuple[ActionReceipt, ...], delivery: Any, user_input: str, workspace: str | None,
) -> tuple[ActionReceipt, ...]:
    """Bind child observations to exact parent targets, never to a basename alone."""
    children = child_payloads(delivery)
    if not children or any(child.get("requires_review") is not False for child in children):
        return ()
    targets = {
        resolve_path_from_workspace(goal.target, workspace=workspace)
        for goal in requested_actions(user_input) if goal.kind == "file" and goal.target
    }
    # Siblings have no observation order. Conflicting versions need a fresh read.
    revisions: dict[str, set[str]] = {}
    for read in reads:
        if read.target in targets:
            revisions.setdefault(read.target, set()).add(read.version)
    return tuple(read for read in reads if len(revisions.get(read.target, ())) == 1)


def missed_child_instructions(evidence: Sequence[ToolExecutionEvidence], version: int) -> str:
    """Refer to the parent's actual user messages without copying their content."""
    outstanding = [
        {"worker_id": child.get("worker_id"), "assigned_instruction_version": child["assigned_instruction_version"]}
        for child in _assignments(evidence).values()
        if child["assigned_instruction_version"] != version
    ]
    if not outstanding:
        return ""
    return (
        f"Parent instruction version {version}. Later user updates remain unapplied by these children: "
        f"{json.dumps(outstanding, separators=(',', ':'))}. "
        "Compare their deliveries with the user updates before relying on them. Reuse unaffected work. "
        "Do not repeat an effect or infer that a completed child followed a later instruction."
    )


def revise_child_evidence(
    messages: list[dict[str, Any]], evidence: list[ToolExecutionEvidence], version: int,
) -> None:
    """Retire delegated proofs and note missed instructions with the triggering update."""
    if notice := missed_child_instructions(evidence, version):
        for index, item in enumerate(evidence):
            if item.tool_name == "agent" and item.action_receipts:
                evidence[index] = replace(item, action_receipts=())
        messages.append(build_runtime_message(ModelContextItemKind.RUNTIME_CONTROL, f"[Runtime child review]\n{notice}"))

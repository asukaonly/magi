"""Parent-owned instruction coverage for child deliveries and later corrections."""

from __future__ import annotations

from collections.abc import Sequence
import json
from typing import Any

from ....utils.model_context_messages import ModelContextItemKind, build_runtime_message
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

def append_child_review(
    messages: list[dict[str, Any]], evidence: Sequence[ToolExecutionEvidence], version: int,
) -> None:
    """Record the coverage gap once with its triggering user update."""
    if notice := missed_child_instructions(evidence, version):
        messages.append(build_runtime_message(ModelContextItemKind.RUNTIME_CONTROL, f"[Runtime child review]\n{notice}"))

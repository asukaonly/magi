"""Prove the proposed input before it enters approval or execution."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from typing import Any

from magi.control.actions.property_request import requested_property
from magi.control.actions.verification import requires_record_check, supplies_replacement
from magi.core.tool_scope import EXTERNAL_SEND_NAMES, is_external_send
from magi.memory.fact_application import ReleasedPage, VerifiedLiteral, verify_literal

from .instructions import RunInstructions
from .evidence import ToolExecutionEvidence
from .tool_metadata import ToolEffectClass


@dataclass(frozen=True, slots=True)
class InputBasis:
    parameter: str
    literal: VerifiedLiteral

    def preview(self) -> str:
        fact = self.literal
        return json.dumps({
            "subject": fact.subject or "self", "attribute": fact.attribute,
            "parameter": self.parameter, "value": fact.value,
            "source": fact.memory_ref, "version": fact.version[:12], "range": [fact.start, fact.end],
        }, ensure_ascii=False)


class UnverifiedInput(ValueError):
    """The caller must request a current value or obtain better evidence."""


def _disclosed_records(row: ToolExecutionEvidence) -> bool:
    """Excerpts and structured results can disclose data without proving an exact value."""
    if row.released_records:
        return True
    recall = row.result.get("recall") if isinstance(row.result, dict) else None
    if not isinstance(recall, dict):
        return row.success
    return bool(
        recall.get("findings") or recall.get("structured_results") or recall.get("entity_refs")
        or recall.get("asset_refs") or recall.get("status") == "found"
    )


def _proposed_input(name: str, arguments: Mapping[str, Any]) -> tuple[str, str] | None:
    """Match the value-bearing parameter, never an argument that just mentions it."""
    keys: tuple[str, ...]
    if is_external_send(name):
        keys = ("text", "body", "message")
    elif name == "file_write":
        keys = ("content",)
    elif name == "file_edit":
        keys = ("new_string",)
    else:
        keys = tuple(arguments)
    present = [key for key in keys if key in arguments]
    if len(present) != 1:
        return None
    key = present[0]
    value = arguments[key]
    return (key, value) if isinstance(value, str) else None


def verify_proposal(
    name: str, arguments: Mapping[str, Any], *, effect: ToolEffectClass,
    instructions: RunInstructions, evidence: Sequence[ToolExecutionEvidence],
) -> InputBasis | None:
    """Read-only information gathering remains available to resolve missing details."""
    if name in {
        "memory_query", "read_chat_attachment", "ask_user_question", "todo_write",
        "get-capabilities", "find-relevant-tools",
    }:
        return None
    if name == "file_read" and any(
        g.kind == "save" and g.target and g.target == arguments.get("path") for g in instructions.actions.required
    ):
        return None
    reads = [item for item in evidence if item.tool_name == "memory_query"]
    proposed = _proposed_input(name, arguments)
    consequential = is_external_send(name) or effect in {
        ToolEffectClass.EXTERNAL_WRITE, ToolEffectClass.DESTRUCTIVE, ToolEffectClass.UNKNOWN,
    }
    fields = arguments.get("fields")
    external = effect is ToolEffectClass.EXTERNAL_WRITE
    creating = external and name == "personal_task_update" and arguments.get("action") == "create"
    scheduling = external and name == "schedule" and arguments.get("action") == "add"
    stores_content = name in {"file_write", "file_edit"} or scheduling
    if creating and isinstance(fields, Mapping) and not fields.get("references") and not fields.get("parent_id"):
        stores_content = True
        # A literal can cover a standalone title, never a note, link or scheduled prompt.
        if not fields.get("body_md") and not arguments.get("note") and any(
            g.kind in {"task", "reminder"} and g.literal_title and g.literal_title == fields.get("title")
            for g in instructions.current_goals
        ):
            consequential = False
    if (
        name in EXTERNAL_SEND_NAMES and proposed and proposed[0] == "text"
        and arguments.keys() <= {"channel_id", "delivery_id", "recipient", "text"}
        and any(
            g.kind == "send" and g.target and g.target == arguments.get("recipient") and g.specifies_content(proposed[1])
            for g in instructions.current_goals
        )
    ):
        consequential = False
    if not requires_record_check(
        instructions.conditions, has_read=bool(reads), disclosed=any(map(_disclosed_records, reads)),
        consequential=consequential, stores_content=stores_content,
    ):
        return None
    if proposed is not None and instructions.follow_ups and supplies_replacement(instructions.current, proposed[1]):
        return None
    pages = [
        ReleasedPage(row.evidence_id, row.result["recall"], row.released_records)
        for row in reads if row.success and row.instruction_version == instructions.version
        and isinstance(row.result, dict) and isinstance(row.result.get("recall"), dict)
    ]
    selection = requested_property(instructions.current)
    literal = verify_literal(pages, matches_property=selection.matches) if selection else None
    if literal is None or proposed is None or proposed[1] != literal.value:
        raise UnverifiedInput(
            "No single current original establishes this parameter for the requested subject and property. "
            "Read the relevant original or ask for the exact value. Do not claim an operation occurred."
        )
    return InputBasis(proposed[0], literal)

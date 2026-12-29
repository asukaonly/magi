"""Prove the proposed input before it enters approval or execution."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from typing import Any

from magi.control.actions.verification import requires_record_check, supplies_replacement
from magi.core.tool_scope import is_external_send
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
    candidates = [(key, arguments[key]) for key in keys if isinstance(arguments.get(key), str)]
    return candidates[0] if len(candidates) == 1 else None


def verify_proposal(
    name: str, arguments: Mapping[str, Any], *, effect: ToolEffectClass,
    instructions: RunInstructions, evidence: Sequence[ToolExecutionEvidence],
) -> InputBasis | None:
    """Read-only information gathering remains available to resolve missing details."""
    if name in {"memory_query", "read_chat_attachment", "ask_user_question", "todo_write", "capabilities"}:
        return None
    reads = [item for item in evidence if item.tool_name == "memory_query"]
    consequential = is_external_send(name) or effect in {
        ToolEffectClass.EXTERNAL_WRITE, ToolEffectClass.DESTRUCTIVE, ToolEffectClass.UNKNOWN,
    }
    if not requires_record_check(instructions.text, has_read=bool(reads), consequential=consequential):
        return None
    proposed = _proposed_input(name, arguments)
    if proposed is not None and instructions.follow_ups and supplies_replacement(instructions.follow_ups[-1], proposed[1]):
        return None
    pages = [
        ReleasedPage(row.evidence_id, row.result["recall"], row.released_records)
        for row in reads if row.success and row.instruction_version == instructions.version
        and isinstance(row.result, dict) and isinstance(row.result.get("recall"), dict)
    ]
    literal = verify_literal(instructions.text, pages)
    if literal is None or proposed is None or proposed[1] != literal.value:
        raise UnverifiedInput(
            "No single current original establishes this parameter for the requested subject and property. "
            "Read the relevant original or ask for the exact value. Do not claim an operation occurred."
        )
    return InputBasis(proposed[0], literal)

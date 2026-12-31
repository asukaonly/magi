"""Prove the proposed input before it enters approval or execution."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from typing import Any

from magi.core.tool_scope import EXTERNAL_SEND_NAMES, is_external_send
from magi.memory.evidence.released import record_key
from magi.memory.fact_application import ReleasedPage, VerifiedLiteral, verify_literal

from .instructions import RunInstructions
from .evidence import ToolExecutionEvidence
from .tool_metadata import ToolEffectClass


INPUT_TOOLS = EXTERNAL_SEND_NAMES | {"file_write", "file_edit", "personal_task_update"}
INPUT_SOURCE = "input_source"


@dataclass(frozen=True, slots=True)
class InputBasis:
    parameter: str
    source: str
    literal: VerifiedLiteral | None = None

    def preview(self) -> str:
        fact = self.literal
        if fact is None:
            return json.dumps({"parameter": self.parameter, "source": self.source, "verified_record": False})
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


def input_sources(evidence: Sequence[ToolExecutionEvidence], revision: int) -> list[str]:
    """Offer only identifiers from whole records shown in this revision."""
    reads = [row for row in evidence if row.tool_name == "memory_query"]
    if not any(map(_disclosed_records, reads)):
        return []
    refs = {"owner"}
    for row in reads:
        if not row.success or row.instruction_version != revision or not row.released_records:
            continue
        recall = row.result.get("recall") if isinstance(row.result, dict) else None
        if not isinstance(recall, dict):
            continue
        for finding in recall.get("findings") or ():
            if isinstance(finding, dict) and record_key(finding) in row.released_records:
                refs.add(finding["memory_ref"])
    return sorted(refs)


def _proposed_input(name: str, arguments: Mapping[str, Any]) -> tuple[str, str] | None:
    """A citation binds one content field and cannot authorize an extra payload."""
    if name in EXTERNAL_SEND_NAMES and arguments.keys() <= {"channel_id", "delivery_id", "recipient", "text"}:
        key = "text"
    elif name in {"file_write", "file_edit"}:
        key = "content" if name == "file_write" else "new_string"
    elif name == "personal_task_update" and arguments.get("action") == "create" and not arguments.get("note"):
        fields = arguments.get("fields")
        if not isinstance(fields, Mapping) or fields.keys() - {
            "title", "kind", "status", "due", "defer_until", "remind_at", "timezone",
        }:
            return None
        key, arguments = "title", fields
    else:
        return None
    value = arguments.get(key)
    return (key, value) if isinstance(value, str) and value else None


def requires_source(name: str, effect: ToolEffectClass) -> bool:
    """Limit private data flow by the receiving capability, independent of phrasing."""
    if name in {"todo_write", "ask_user_question", "get-capabilities", "find-relevant-tools"}:
        return False
    return name in INPUT_TOOLS or is_external_send(name) or effect in {
        ToolEffectClass.EXTERNAL_WRITE, ToolEffectClass.DESTRUCTIVE, ToolEffectClass.UNKNOWN,
    }


def verify_proposal(
    name: str, arguments: Mapping[str, Any], *, effect: ToolEffectClass,
    instructions: RunInstructions, evidence: Sequence[ToolExecutionEvidence],
    source: object = None,
) -> InputBasis | None:
    """Bind a declared source once. A release never grants permission to publish it."""
    reads = [item for item in evidence if item.tool_name == "memory_query"]
    disclosed = any(map(_disclosed_records, reads))
    if source is None and (not disclosed or not requires_source(name, effect)):
        return None
    proposed = _proposed_input(name, arguments)
    if not proposed or not isinstance(source, str) or not source:
        raise UnverifiedInput("Identify the input source for this operation or request a new value.")
    parameter, value = proposed
    if source == "owner":
        if value not in instructions.current:
            raise UnverifiedInput("The input is not a literal from the current owner message.")
    elif source == "composed":
        if name not in {"file_write", "file_edit"}:
            raise UnverifiedInput("A composed workspace document cannot prove a delivery or task value.")
    else:
        pages = [
            ReleasedPage(row.evidence_id, row.result["recall"], row.released_records)
            for row in reads if row.success and row.instruction_version == instructions.version
            and isinstance(row.result, dict) and isinstance(row.result.get("recall"), dict)
        ]
        literal = verify_literal(pages, memory_ref=source)
        if literal is None or literal.value != value:
            raise UnverifiedInput("This citation does not establish the exact input. Request a current value.")
        return InputBasis(parameter, source, literal)
    return InputBasis(parameter, source) if disclosed else None

"""Current-run evidence eligible to close plan items."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass

from magi_plugin_sdk.workspace_paths import resolve_path_from_workspace

from magi.control.run_plan import FINAL_RESPONSE_EVIDENCE_REF, USER_INPUT_EVIDENCE_REF

from .action_binding import RECEIPT_TOOLS, ActionReceipt
from .action_receipts import current_receipts
from .evidence import ToolExecutionEvidence


_GOVERNANCE = frozenset({
    "todo_write", "enter_plan_mode", "exit_plan_mode", "ask_user_question",
    "capabilities", "get-capabilities", "find-relevant-tools",
})
_TEXT = frozenset({USER_INPUT_EVIDENCE_REF, FINAL_RESPONSE_EVIDENCE_REF})


@dataclass(frozen=True, slots=True)
class PlanEvidence:
    """Use the same evidence policy at versioned mutation and final delivery."""

    tools: tuple[ToolExecutionEvidence, ...]
    text_refs: frozenset[str]

    @classmethod
    def for_dispatch(cls, evidence: Sequence[ToolExecutionEvidence], user_input: str) -> PlanEvidence:
        # Text deliverables may be declared before their answer exists.
        # Final evaluation only includes references to actual nonempty text.
        refs = {FINAL_RESPONSE_EVIDENCE_REF}
        if user_input.strip():
            refs.add(USER_INPUT_EVIDENCE_REF)
        return cls(tuple(evidence), frozenset(refs))

    def bind_target(self, proof: str, target: str, refs: tuple[str, ...]) -> str | None:
        """Resolve a new object once, then persist its identity with the item."""
        if not target and proof in {"task", "reminder", "schedule"} and len(refs) == 1:
            created = {
                row.target for item in self.tools if item.evidence_id == refs[0]
                for row in item.action_receipts if row.kind == proof and row.operation in {"create", "add"}
            }
            if len(created) != 1:
                return None
            target = created.pop()
        return target if self(proof, target, refs) else None

    def __call__(self, proof: str, target: str, refs: tuple[str, ...]) -> bool:
        cited = [item for item in self.tools if item.evidence_id in refs]
        if len(cited) != len(refs) or {item.evidence_id for item in cited} != set(refs):
            return False
        if not all(_eligible(item) for item in cited):
            return False
        if proof in _TEXT:
            return not target and proof in self.text_refs
        if not refs:
            return False
        if proof == "tool":
            return bool(target) and all(item.tool_name == target and _tool_proof(item) for item in cited)
        if not target or not all(
            any(_matches(proof, target, row) for row in item.action_receipts) for item in cited
        ):
            return False
        return any(
            _matches(proof, target, row)
            and (row.kind != "file" or proof == "file_excerpt"
                 or (row.version and row.offset == 0 and row.complete))
            for row, _ in current_receipts(self.tools, refs)
        )


def _matches(proof: str, target: str, row: ActionReceipt) -> bool:
    if not row.confirmed:
        return False
    if proof == "attachment":
        return row.operation == "read_chat_attachment" and target == row.target
    if proof in {"file_read", "file_excerpt"}:
        if row.operation != "file_read" or (proof == "file_excerpt" and row.range_end <= row.offset):
            return False
        proof = "file"
    if proof in {"file", "save"}:
        target = resolve_path_from_workspace(target, workspace=row.workspace)
    return proof == row.kind and target == row.target


def _tool_proof(item: ToolExecutionEvidence) -> bool:
    """A read-only listing proves the query, never a change or the contents of a listed object."""
    return item.tool_name not in RECEIPT_TOOLS or (item.effect_class == "read_only" and not item.action_receipts)


def _eligible(item: ToolExecutionEvidence) -> bool:
    return item.success and not item.uncertain and item.tool_name not in _GOVERNANCE


def plan_reference(item: ToolExecutionEvidence) -> str:
    """Expose the exact, host-issued citation while a model can maintain a plan."""
    if not _eligible(item):
        return ""
    confirmed = []
    for row in item.action_receipts:
        if not row.confirmed:
            continue
        proof: str = row.kind
        if row.kind == "file":
            if row.operation == "read_chat_attachment":
                proof = "attachment"
            else:
                proof = "file_read" if row.complete and row.offset == 0 else "file_excerpt"
        confirmed.append({"proof": proof, "target": row.target})
    if not confirmed and _tool_proof(item):
        confirmed.append({"proof": "tool", "target": item.tool_name})
    if not confirmed:
        return ""
    return json.dumps({"evidence_ref": item.evidence_id, "confirmed": confirmed}, ensure_ascii=False) + "\n"

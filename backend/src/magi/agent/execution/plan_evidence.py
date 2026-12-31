"""Current-run evidence eligible to close plan items."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from magi.control.run_plan import FINAL_RESPONSE_EVIDENCE_REF, USER_INPUT_EVIDENCE_REF

from .action_receipts import action_coverage
from .evidence import ToolExecutionEvidence
from .instructions import RunInstructions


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

    def __call__(self, content: str, refs: tuple[str, ...]) -> bool:
        available = {
            reference
            for item in self.tools
            if item.success and not item.uncertain and item.tool_name not in _GOVERNANCE
            for reference in (item.evidence_id, item.tool_call_id)
            if reference and reference not in _TEXT
        }
        if not refs or not set(refs).issubset(available | self.text_refs):
            return False
        return not action_coverage(RunInstructions(content), list(self.tools), refs=refs).missing

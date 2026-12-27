"""Current-run proof for each requested action, independent of success wording."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from magi.i18n import catalog_reply_locale, get_current_language, t
from magi.utils.path_utils import resolve_path_from_workspace

from .action_binding import ActionReceipt
from .action_claims import (
    ActionGoal, claims_draft_delivery, disclaims_action, explicit_targets, requested_actions, unsupported_read_claim,
)
from .action_time import matches_time
from .evidence import ToolExecutionEvidence

_QUOTED = re.compile(r'["“「\x60]([^"”」\x60\n]{1,300})["”」\x60]')
_STATUS = (
    ("completed", r"完成|\b(?:complete|completed|done)\b"),
    ("cancelled", r"取消|\bcancel(?:led)?\b"),
    ("waiting", r"等待|\bwaiting\b"),
    ("active", r"进行中|\bactive\b"),
)
_TASK_OP = (
    ("delete", r"删除|\bdelete\b"),
    ("create", r"新建|创建|添加|加个|记个|\b(?:create|add)\b"),
    ("update", r"修改|更新|\bupdate\b"),
)


def _file_matches(target: str, receipt: ActionReceipt, *, display: bool) -> bool:
    if not target:
        return True
    if receipt.operation == "read_chat_attachment":
        return target == receipt.label
    actual = Path(receipt.target)
    if display and target == actual.name:
        return True
    return actual == Path(resolve_path_from_workspace(target, workspace=receipt.workspace))


def _clock(evidence: list[ToolExecutionEvidence], entry: ToolExecutionEvidence) -> tuple[float, str]:
    for item in reversed(evidence):
        if item.tool_name != "current_time" or not item.success or not isinstance(item.result, dict):
            continue
        if item.result.get("basis") != "interaction_client":
            continue
        try:
            now = datetime.fromisoformat(item.result["local_datetime"])
            if now.tzinfo is not None and isinstance(item.result["timezone"], str):
                return now.timestamp(), item.result["timezone"]
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            continue
    return entry.created_at_ms / 1000, ""


def _task_matches(text: str, receipt: ActionReceipt) -> bool:
    operation = next((op for op, pattern in _TASK_OP if re.search(pattern, text, re.I)), None)
    if operation and operation != receipt.operation:
        return False
    state = next((status for status, pattern in _STATUS if re.search(pattern, text, re.I)), None)
    return state is None or state == receipt.status


def _matches(
    goal: ActionGoal, receipt: ActionReceipt, *, reference: float, client_zone: str, display: bool = False,
) -> bool:
    if receipt.kind != goal.kind or not receipt.confirmed:
        return False
    text = goal.clause
    if goal.kind in {"save", "send"}:
        body = _QUOTED.search(text)
        if body and body[1] != goal.target and hashlib.sha256(body[1].encode()).hexdigest() != receipt.content_digest:
            return False
    if goal.kind in {"file", "save"}:
        if not _file_matches(goal.target, receipt, display=display):
            return False
        if goal.kind == "file":
            if re.search(r"第一行|first line", text, re.I) and receipt.offset != 0:
                return False
            if re.search(r"全文|完整|所有内容|entire file|whole file", text, re.I):
                return receipt.offset == 0 and receipt.complete
        return True
    if goal.target and goal.target != receipt.target:
        return False
    if goal.kind == "send":
        return True
    label = _QUOTED.search(text)
    if label and label[1].strip() != receipt.label:
        return False
    if goal.kind == "task":
        return _task_matches(text, receipt)
    subject = re.search(r"(?:点(?:半)?|分|:\d{2}|提醒我)\s*([^，。！？\d]{1,40}?)的提醒", text)
    if subject and subject[1].strip() not in receipt.label:
        return False
    return matches_time(text, receipt, reference=reference, client_zone=client_zone)


_BoundReceipt = tuple[ActionReceipt, ToolExecutionEvidence]


def _read_coverage(pages: list[_BoundReceipt]) -> _BoundReceipt:
    """Merge overlapping pages, stopping at the first hole in the cited revision."""
    pages.sort(key=lambda row: row[0].offset)
    first, entry = pages[0]
    end = first.range_end
    complete = first.complete
    for page, _ in pages[1:]:
        if page.offset > end:
            break
        end = max(end, page.range_end)
        complete |= page.complete
    return replace(first, range_end=end, complete=complete), entry


def _current(
    evidence: list[ToolExecutionEvidence], refs: tuple[str, ...] | None,
) -> list[_BoundReceipt]:
    latest: dict[tuple[str, str], _BoundReceipt] = {}
    reads: dict[tuple[str, str], list[_BoundReceipt]] = {}
    for item in evidence:
        cited = refs is None or any(key in refs for key in (item.tool_call_id, item.evidence_id))
        for receipt in item.action_receipts:
            settled = receipt.confirmed and item.success and not item.uncertain
            if receipt.kind == "file":
                key = (receipt.operation, receipt.target)
                pages = reads.setdefault(key, [])
                if not settled or not receipt.version or (pages and pages[-1][0].version != receipt.version):
                    pages.clear()
                if settled and cited:
                    pages.append((receipt, item))
                continue
            if receipt.kind == "save" and (item.success or item.uncertain):
                reads.pop(("file_read", receipt.target), None)
            key = (receipt.kind, receipt.target)
            if settled and item.effect_class != "read_only" and cited:
                latest[key] = (receipt, item)
            else:
                latest.pop(key, None)
    return [*latest.values(), *(_read_coverage(pages) for pages in reads.values() if pages)]


def observed_file_reads(evidence: list[ToolExecutionEvidence]) -> tuple[ActionReceipt, ...]:
    """Collect only current, fully displayed file revisions observed by this executor."""
    return tuple(
        receipt for receipt, source in _current(evidence, None)
        if source.tool_name == "file_read" and receipt.operation == "file_read"
        and receipt.version and receipt.offset == 0 and receipt.complete
    )


@dataclass(frozen=True, slots=True)
class ActionCoverage:
    verified: tuple[ActionGoal, ...]
    missing: tuple[ActionGoal, ...]

    def partial_message(self, user_input: str) -> str:
        """Name verified objectives using user-supplied targets only."""
        language = get_current_language(default="") or catalog_reply_locale(user_input)

        def describe(goal: ActionGoal) -> str:
            label = t(f"chat.action.kind_{goal.kind}", language=language)
            return f"{label} {goal.target}".strip()

        if self.verified and not self.missing:
            return t(
                "chat.action.verified", language=language,
                verified=", ".join(dict.fromkeys(map(describe, self.verified))),
            )
        message: str = t(
            "chat.action.partial", language=language,
            verified=", ".join(dict.fromkeys(map(describe, self.verified))),
            missing=", ".join(dict.fromkeys(map(describe, self.missing))),
        )
        return message


def action_coverage(
    user_input: str, evidence: list[ToolExecutionEvidence], *, reply: str = "",
    refs: tuple[str, ...] | None = None,
) -> ActionCoverage:
    """Check every requested target against settled, non-superseded evidence."""
    goals = requested_actions(user_input)
    if reply and not any(g.kind == "send" for g in goals) and claims_draft_delivery(user_input, reply):
        goals += (ActionGoal("send", ""),)
    if not goals or (reply and disclaims_action(goals, reply)):
        return ActionCoverage((), ())
    available = _current(evidence, refs)
    matched, missing = [], []
    kinds = {g.kind for g in goals}
    for goal in goals:
        for index, (receipt, entry) in enumerate(available):
            now, zone = _clock(evidence, entry)
            if not _matches(goal, receipt, reference=now, client_zone=zone):
                continue
            same_kind = [g for g in goals if g.kind == goal.kind]
            if reply and len(same_kind) == 1:
                if goal.kind == "reminder" and not matches_time(reply, receipt, reference=now, client_zone=zone):
                    continue
                if (len(kinds) == 1 or goal.kind in {"send", "task"}) and any(
                    not _matches(ActionGoal(goal.kind, "", target), receipt, reference=now, client_zone=zone, display=True)
                    for target in explicit_targets(goal.kind, reply[:400])
                ):
                    continue
            available.pop(index)
            matched.append(goal)
            break
        else:
            missing.append(goal)
    return ActionCoverage(tuple(matched), tuple(missing))


def receipt_gap(user_input: str, response: str, evidence: list[ToolExecutionEvidence]) -> str | None:
    """Select an evidence-bounded reply before committing a proposed final."""
    scope = unsupported_read_claim(user_input, response, tasks_only=_only_empty_tasks(evidence))
    if scope:
        return scope
    coverage = action_coverage(user_input, evidence, reply=response)
    if not coverage.missing:
        return None
    if coverage.verified:
        return "partial"
    return "file" if all(goal.kind == "file" for goal in coverage.missing) else "unconfirmed"


def _only_empty_tasks(evidence: list[ToolExecutionEvidence]) -> bool:
    """An exact empty to-do view cannot establish an empty calendar or history."""
    empty = False
    for entry in evidence:
        if not entry.success or entry.tool_name in {"find-relevant-tools", "current_time", "environment_query"}:
            continue
        if entry.tool_name == "memory_query" and isinstance(entry.result, dict):
            recall = entry.result.get("recall")
            if isinstance(recall, dict) and recall.get("findings") == [] and not recall.get("structured_results"):
                coverage = recall.get("coverage")
                if not isinstance(coverage, dict) or coverage.get("can_claim_total") is not True:
                    continue
        if entry.tool_name != "personal_task_query" or not isinstance(entry.result, dict):
            return False
        if entry.result.get("items") != [] or entry.result.get("total") != 0:
            return False
        empty = True
    return empty

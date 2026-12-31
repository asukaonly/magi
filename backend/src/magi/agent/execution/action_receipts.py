"""Current-run proof for each requested action, independent of success wording."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from magi.control.actions.assertions import review_assertions, unsupported_read_claim
from magi.control.actions.goals import ActionGoal
from magi.i18n import catalog_reply_locale, get_current_language, t
from magi_plugin_sdk.workspace_paths import resolve_path_from_workspace

from .action_binding import ActionReceipt
from .evidence import ToolExecutionEvidence
from .instructions import RunInstructions


def _file_matches(target: str, receipt: ActionReceipt, *, display: bool) -> bool:
    if not target:
        return True
    if receipt.operation == "read_chat_attachment":
        return target == receipt.label
    actual = Path(receipt.target)
    if display and target == actual.name:
        return True
    return actual == Path(resolve_path_from_workspace(target, workspace=receipt.workspace))


def _client_clock(item: ToolExecutionEvidence) -> tuple[float, str] | None:
    if item.tool_name != "current_time" or not item.success or not isinstance(item.result, dict):
        return None
    if item.result.get("basis") != "interaction_client":
        return None
    try:
        now = datetime.fromisoformat(item.result["local_datetime"])
        zone = item.result.get("timezone")
        if now.tzinfo is not None and isinstance(zone, str) and zone:
            return now.timestamp(), zone
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return None
    return None


def interaction_clock(evidence: Sequence[ToolExecutionEvidence], reference: float) -> tuple[float, str]:
    return next((clock for item in reversed(evidence) if (clock := _client_clock(item))), (reference, ""))


def _matches(
    goal: ActionGoal, receipt: ActionReceipt, *, clock: tuple[float, str], display: bool = False,
) -> bool:
    if receipt.kind != goal.kind or not receipt.confirmed:
        return False
    if goal.content_digest and goal.content_digest != receipt.content_digest:
        return False
    if goal.kind in {"file", "save"}:
        if not _file_matches(goal.target, receipt, display=display):
            return False
        if (goal.first_line or goal.full_file) and receipt.offset != 0:
            return False
        return not goal.full_file or receipt.complete
    if goal.target and goal.target != receipt.target:
        return False
    return goal.matches_fields(
        title=receipt.label, operation=receipt.operation, status=receipt.status,
        instant=receipt.instant, zone=receipt.zone, clock=clock, display=display,
    )


_BoundReceipt = tuple[ActionReceipt, ToolExecutionEvidence]


def _read_coverage(pages: list[_BoundReceipt]) -> _BoundReceipt:
    """Merge overlapping pages, stopping at the first hole in the cited revision."""
    pages.sort(key=lambda row: row[0].offset)
    first, entry = pages[0]
    end = first.range_end
    complete = first.complete
    for page, source in pages[1:]:
        if page.offset > end:
            break
        if source.action_goal_ids is not None:
            common = source.action_goal_ids if entry.action_goal_ids is None else tuple(
                goal for goal in entry.action_goal_ids if goal in source.action_goal_ids
            )
            entry = replace(entry, action_goal_ids=common)
        end = max(end, page.range_end)
        complete |= page.complete
    return replace(first, range_end=end, complete=complete), entry


def _current(
    evidence: list[ToolExecutionEvidence], refs: tuple[str, ...] | None,
) -> list[_BoundReceipt]:
    latest: dict[tuple[str, str], _BoundReceipt] = {}
    reads: dict[tuple[str, str], list[_BoundReceipt]] = {}
    deliveries: dict[str, _BoundReceipt] = {}
    observed: set[str] = set()
    for item in evidence:
        cited = refs is None or any(key in refs for key in (item.tool_call_id, item.evidence_id))
        for receipt in item.action_receipts:
            settled = receipt.confirmed and item.success and not item.uncertain
            if receipt.kind == "send":
                # Independent deliveries do not supersede one another. A replay
                # cannot prove a second delivery even under a new tool call id.
                if (settled and cited and item.effect_class != "read_only" and receipt.delivery_key
                        and receipt.remote_key and receipt.remote_key not in observed):
                    deliveries.setdefault(receipt.delivery_key, (receipt, item))
                    observed.add(receipt.remote_key)
                continue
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
    return [*latest.values(), *deliveries.values(), *(_read_coverage(pages) for pages in reads.values() if pages)]


def observed_file_reads(evidence: list[ToolExecutionEvidence]) -> tuple[ActionReceipt, ...]:
    """Collect only current, fully displayed file revisions observed by this executor."""
    return tuple(
        receipt for receipt, source in _current(evidence, None)
        if source.tool_name == "file_read" and receipt.operation == "file_read"
        and receipt.version and receipt.offset == 0 and receipt.complete
    )


def _assign(candidates: list[list[int]]) -> dict[int, int]:
    """Find a one-to-one proof assignment, including overlapping requirements."""
    assignments: dict[int, int] = {}
    used: dict[int, int] = {}
    for start in sorted(range(len(candidates)), key=lambda i: len(candidates[i])):
        # An augmenting path can move an already matched flexible requirement
        # to an alternative proof. Iterate to avoid recursion on large plans.
        queue = [start]
        parents: dict[int, int] = {}
        for goal in queue:
            for proof in candidates[goal]:
                if proof in parents:
                    continue
                parents[proof] = goal
                if proof in used:
                    queue.append(used[proof])
                    continue
                while True:
                    owner = parents[proof]
                    previous = assignments.get(owner)
                    assignments[owner] = proof
                    used[proof] = owner
                    if previous is None:
                        break
                    proof = previous
                break
            else:
                continue
            break
    return assignments


@dataclass(frozen=True, slots=True)
class ActionCheck:
    goal: ActionGoal
    evidence_id: str | None


@dataclass(frozen=True, slots=True)
class ActionCoverage:
    checks: tuple[ActionCheck, ...]
    disputed_details: bool = False
    limitation: bool = False
    read_scope: str | None = None

    @property
    def gap(self) -> str | None:
        if self.read_scope:
            return self.read_scope
        if self.limitation or not (self.missing or self.disputed_details):
            return None
        if self.verified:
            return "partial"
        return "file" if all(goal.kind == "file" for goal in self.missing) else "unconfirmed"

    @property
    def verified(self) -> tuple[ActionGoal, ...]:
        return tuple(item.goal for item in self.checks if item.evidence_id)

    @property
    def missing(self) -> tuple[ActionGoal, ...]:
        return tuple(item.goal for item in self.checks if not item.evidence_id)

    def partial_message(self, user_input: str) -> str:
        """Disambiguate repeated destinations by request order without exposing their bodies."""
        language = get_current_language(default="") or catalog_reply_locale(user_input)
        keys = [(item.goal.kind, item.goal.target) for item in self.checks]
        counts = Counter(keys)
        labels: dict[bool, list[str]] = {True: [], False: []}
        for index, item in enumerate(self.checks):
            kind, target = keys[index]
            label = t(f"chat.action.kind_{kind}", language=language)
            name = f"{label} {target}".strip()
            if counts[keys[index]] > 1:
                name += f" (#{index + 1})"
            labels[bool(item.evidence_id)].append(name)

        verified = ", ".join(labels[True])
        if not labels[False]:
            key = "verified_with_conflict" if self.disputed_details else "verified"
            return str(t(f"chat.action.{key}", language=language, verified=verified))
        return str(t("chat.action.partial", language=language, verified=verified, missing=", ".join(labels[False])))


def action_coverage(
    instructions: RunInstructions, evidence: list[ToolExecutionEvidence], *, reply: str = "",
    refs: tuple[str, ...] | None = None,
) -> ActionCoverage:
    """Check every requested target against settled, non-superseded evidence."""
    goals = instructions.actions.required
    scope = unsupported_read_claim(instructions.text, reply, tasks_only=_only_empty_tasks(evidence)) if reply else None
    review = review_assertions(instructions.text, reply, goals)
    if not (goals or review.claims):
        return ActionCoverage((), read_scope=scope)
    available = _current(evidence, refs)
    # A later time query cannot move the reference point of an earlier registration.
    clocks: dict[str, tuple[float, str]] = {}
    current: tuple[float, str] | None = None
    for item in evidence:
        current = _client_clock(item) or current
        if item.action_receipts:
            clocks[item.evidence_id] = current or (item.created_at_ms / 1000, "")

    def candidates(goal: ActionGoal, *, display: bool) -> list[int]:
        goal_id = goal.fingerprint()
        return [
            i for i, (receipt, entry) in enumerate(available)
            if (display or refs is not None or entry.action_goal_ids is None or goal_id in entry.action_goal_ids)
            and _matches(goal, receipt, clock=clocks[entry.evidence_id], display=display)
        ]

    assigned = _assign([candidates(goal, display=False) for goal in goals])
    checks = [
        ActionCheck(goal, available[assigned[i]][1].evidence_id if i in assigned else None)
        for i, goal in enumerate(goals)
    ]
    if review.limitation:
        if not review.denial or not any(check.evidence_id and check.goal.kind != "file" for check in checks):
            return ActionCoverage(tuple(checks), limitation=True, read_scope=scope)
        # Avoid denying an already verified mutation or inviting a duplicate.
        return ActionCoverage(tuple(checks), disputed_details=True, read_scope=scope)
    # Check the answer independently. A claim about an already requested
    # action must cite one of the receipts that actually proved that request.
    by_kind = {g.kind for g in goals}
    used = set(assigned.values())
    claimed = _assign([
        [index for index in candidates(claim, display=True) if claim.kind not in by_kind or index in used]
        for claim in review.claims
    ])
    # Additional descriptions of one state do not consume extra receipts.
    disputed = any(not any(i in used for i in candidates(detail, display=True)) for detail in review.details)
    for idx, claim in enumerate(review.claims):
        if idx in claimed:
            continue
        if claim.kind not in by_kind:
            # Never display a target supplied only by an untrusted answer.
            checks.append(ActionCheck(ActionGoal(claim.kind), None))
        else:
            disputed = True
    return ActionCoverage(tuple(checks), disputed_details=disputed, read_scope=scope)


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

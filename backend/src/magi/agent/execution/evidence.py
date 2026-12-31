"""Evidence collection helpers for completion decisions."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import time
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from typing import Any

from magi_plugin_sdk.file_validation import is_plain_document

from magi.control.run_plan import new_run_reference

from .action_binding import ActionReceipt
from .contracts import EvidenceRef
from magi.tools.effect_ledger import ToolEffectState


AUTHORITY_DENIED = frozenset({"AUTH_REQUIRED", "PERMISSION_DENIED", "POLICY_BLOCKED", "ROLE_NOT_ALLOWED"})


def text_evidence_ref(reference: str, text: str) -> EvidenceRef:
    """Identify the current run's supplied input or proposed text deliverable."""
    return EvidenceRef(
        evidence_id=reference, kind=reference, source="current_run", status="succeeded",
        payload_digest=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        created_at_ms=int(time.time() * 1000),
    )


@dataclass(frozen=True, slots=True)
class ToolExecutionEvidence:
    """Normalized completion-facing view of one tool invocation."""

    tool_name: str
    success: bool
    effect_class: str
    replay_policy: str
    error_code: str | None = None
    result: Any = None
    tool_call_id: str | None = None
    created_at_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    evidence_id: str = field(default_factory=lambda: new_run_reference("obs"))
    action_receipts: tuple[ActionReceipt, ...] = ()
    released_records: tuple[str, ...] = ()
    instruction_version: int = 0
    operation_ref: str | None = None
    effect_state: ToolEffectState | None = None

    @property
    def failed_after_commit(self) -> bool:
        """A committed effect does not turn a failed operation into a successful one."""
        return not self.success and self.effect_state is ToolEffectState.SUCCEEDED

    @property
    def uncertain(self) -> bool:
        return self.error_code == "TOOL_EFFECT_UNCERTAIN" or self.effect_state in {
            ToolEffectState.ATTEMPTING, ToolEffectState.UNCERTAIN,
        }

    def to_ref(self) -> EvidenceRef:
        payload = {
            "tool_name": self.tool_name,
            "success": self.success,
            "effect_class": self.effect_class,
            "replay_policy": self.replay_policy,
            "error_code": self.error_code,
            "result": deepcopy(self.result),
            "tool_call_id": self.tool_call_id,
        }
        encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        return EvidenceRef(
            evidence_id=self.evidence_id,
            kind="tool_execution",
            source=self.tool_name,
            status="succeeded" if self.success else "failed",
            payload_digest=hashlib.sha256(encoded).hexdigest(),
            created_at_ms=self.created_at_ms,
            metadata={
                "effect_class": self.effect_class,
                "effect_state": self.effect_state.value if self.effect_state is not None else None,
                "replay_policy": self.replay_policy,
                "error_code": self.error_code,
                "tool_call_id": self.tool_call_id,
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "tool_name": self.tool_name,
            "success": self.success,
            "effect_class": self.effect_class,
            "replay_policy": self.replay_policy,
            "error_code": self.error_code,
            "result": self.result,
            "tool_call_id": self.tool_call_id,
            "created_at_ms": self.created_at_ms,
            "action_receipts": [asdict(receipt) for receipt in self.action_receipts],
            "released_records": self.released_records,
            "instruction_version": self.instruction_version,
            "operation_ref": self.operation_ref,
            "effect_state": self.effect_state.value if self.effect_state is not None else None,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ToolExecutionEvidence":
        return cls(
            evidence_id=str(value["evidence_id"]),
            tool_name=str(value["tool_name"]),
            success=bool(value["success"]),
            effect_class=str(value["effect_class"]),
            replay_policy=str(value["replay_policy"]),
            error_code=(str(value["error_code"]) if value.get("error_code") is not None else None),
            result=deepcopy(value.get("result")),
            tool_call_id=(
                str(value["tool_call_id"]) if value.get("tool_call_id") is not None else None
            ),
            created_at_ms=int(value["created_at_ms"]),
            action_receipts=tuple(ActionReceipt(**row) for row in value["action_receipts"]),
            released_records=tuple(value["released_records"]),
            instruction_version=int(value["instruction_version"]),
            operation_ref=value["operation_ref"],
            effect_state=ToolEffectState(value["effect_state"]) if value["effect_state"] is not None else None,
        )


@dataclass(frozen=True, slots=True)
class EffectCounts:
    """Ledger observations, distinct from both task fulfillment and read success."""

    applied: int = 0
    failed_no_effect: int = 0
    uncertain: int = 0

    @classmethod
    def from_payload(cls, payload: object) -> EffectCounts | None:
        """Validate the public, content-free subset of a persisted receipt."""
        if not isinstance(payload, dict):
            return None
        counts: dict[str, int] = {}
        for key in ("applied", "failed_no_effect", "uncertain"):
            value = payload.get(key)
            if type(value) is not int or value < 0:
                return None
            counts[key] = value
        return cls(**counts)

    @classmethod
    def collect(cls, evidence: list[ToolExecutionEvidence]) -> "EffectCounts":
        changes = [item for item in evidence if item.tool_name != "todo_write" and not item.uncertain]
        return cls(
            applied=sum(item.effect_state is ToolEffectState.SUCCEEDED for item in changes),
            failed_no_effect=sum(item.effect_state is ToolEffectState.FAILED_NO_EFFECT for item in changes),
            uncertain=sum(item.uncertain for item in evidence),
        )


def _is_validation(item: ToolExecutionEvidence) -> bool:
    """A tool cannot qualify as a verifier by returning a similar payload."""
    return item.tool_name == "verify" or has_inline_validation(item)


def successful_validation_evidence(
    evidence: list[ToolExecutionEvidence],
) -> list[ToolExecutionEvidence]:
    """Retain independently passing targets, including those in mixed batches."""

    return [
        item
        for item in evidence
        if _is_validation(item)
        and item.success
        and any(validation_check_passed(row) for row in validation_checks(item))
    ]


def failed_validation_evidence(
    evidence: list[ToolExecutionEvidence],
) -> list[ToolExecutionEvidence]:
    """Return validation calls that failed or reported invalid outputs."""

    return [
        item
        for item in evidence
        if _is_validation(item)
        and (not item.success or _result_reports_validation_failure(item.result))
    ]


def inconclusive_validation_evidence(
    evidence: list[ToolExecutionEvidence],
) -> list[ToolExecutionEvidence]:
    """Return validation calls that completed without checking every target."""

    return [
        item
        for item in evidence
        if _is_validation(item)
        and item.success
        and _result_reports_validation_inconclusive(item)
    ]


def _result_reports_validation_failure(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    summary = value.get("summary")
    if isinstance(summary, dict):
        failed = summary.get("fail")
        if isinstance(failed, (int, float)) and failed > 0:
            return True
        if summary.get("success") is False:
            return True
    results = value.get("results")
    if isinstance(results, list):
        return any(
            isinstance(item, dict)
            and (
                item.get("success") is False
                or str(item.get("status") or "").lower() in {"fail", "error", "invalid"}
            )
            for item in results
        )
    return value.get("success") is False


def _result_reports_validation_inconclusive(evidence: ToolExecutionEvidence) -> bool:
    """Return whether structured validation completed without checking every target."""

    value = evidence.result
    if not isinstance(value, dict):
        return True
    if value.get("validation_status") == "inconclusive":
        return True
    summary = value.get("summary")
    if isinstance(summary, dict):
        for key in ("skipped", "timeout"):
            count = summary.get(key)
            if isinstance(count, (int, float)) and count > 0:
                return True
    results = _validation_rows(evidence)
    if not results:
        return True
    return any(
        not isinstance(item, dict)
        or str(item.get("status") or "") not in {"pass", "fail", "error", "invalid"}
        or (item.get("status") == "pass" and not _has_check_identity(item))
        for item in results
    )


def _has_check_identity(row: dict[str, Any]) -> bool:
    path, verifier, digest = (row.get(key) for key in ("path", "verifier", "content_sha256"))
    if (
        isinstance(path, str) and bool(path.strip())
        and verifier == "filesystem.absence" and row.get("check_kind") == "absence"
    ):
        return row.get("expected_state") == "absent" and digest is None
    if (
        isinstance(path, str) and path.startswith("settings://")
        and verifier == "settings.readback" and row.get("check_kind") == "settings"
    ):
        return row.get("matched") is True
    return (
        isinstance(path, str)
        and bool(path.strip())
        and isinstance(verifier, str)
        and verifier.strip() not in {"", "(none)"}
        and isinstance(digest, str)
        and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
    )


_FILE_PUBLICATIONS = frozenset({"file_write", "file_edit"})
_INLINE_FILE_CHECKS = _FILE_PUBLICATIONS | {"file_rollback"}


def has_inline_validation(item: ToolExecutionEvidence) -> bool:
    """Only built-in mutation receipts may verify their own saved state."""
    if item.tool_name == "system-settings":
        return bool(validation_checks(item))
    return has_inline_file_validation(item)


def has_inline_file_validation(item: ToolExecutionEvidence) -> bool:
    return item.tool_name in _INLINE_FILE_CHECKS and bool(validation_checks(item))


def _validation_rows(item: ToolExecutionEvidence) -> list[Any]:
    if item.tool_name not in _FILE_PUBLICATIONS:
        results = item.result.get("results") if isinstance(item.result, dict) else None
        return results if isinstance(results, list) else []

    # A save receipt binds the authorized operation to the published bytes.
    # Ignore arbitrary check-shaped data in the payload of a file mutation.
    return [
        {
            "path": receipt.target, "status": "pass", "verifier": "text.readback",
            "check_kind": "readback", "content_sha256": receipt.version,
        }
        for receipt in item.action_receipts
        if item.success and not item.uncertain and receipt.kind == "save"
        and receipt.operation == item.tool_name and receipt.confirmed and receipt.version
        and is_plain_document(Path(receipt.target))
    ]


def validation_checks(item: ToolExecutionEvidence) -> list[dict[str, Any]]:
    """Return structured per-target checks, without interpreting summary prose."""
    return [row for row in _validation_rows(item) if isinstance(row, dict)]


def validation_check_passed(row: dict[str, Any]) -> bool:
    return row.get("status") == "pass" and row.get("success") is not False and _has_check_identity(row)


def _row_matches_scope(row: dict[str, Any], scope: set[str]) -> bool:
    path = row.get("path")
    return not isinstance(path, str) or not path or path in scope


def unresolved_validations(
    candidates: list[ToolExecutionEvidence],
    evidence: list[ToolExecutionEvidence],
    successful: list[ToolExecutionEvidence],
    *,
    required_paths: dict[str, set[str] | None] | None = None,
) -> list[ToolExecutionEvidence]:
    """Keep failed or inconclusive checks until the same targets pass later."""
    unresolved = []
    for index, item in enumerate(evidence):
        if item not in candidates:
            continue
        scope = required_paths.get(item.evidence_id) if required_paths is not None else None
        if scope is not None and item.tool_name == "verify":
            scope = {path for path in scope if not path.startswith("settings://")}
        if scope == set():
            continue
        later = [other for other in evidence[index + 1 :] if other in successful]
        checks = validation_checks(item)
        required = [
            row
            for row in checks
            if not validation_check_passed(row)
        ]
        if scope is not None and required:
            required = [row for row in required if _row_matches_scope(row, scope)]
            if not required:
                continue
        if scope is not None and checks and not any(_row_matches_scope(row, scope) for row in checks):
            continue
        passed = [row for other in later for row in validation_checks(other) if validation_check_passed(row)]
        restored = [
            row for other in successful if other.tool_name == "file_rollback"
            for row in validation_checks(other)
            if row.get("verifier") == "snapshot.restore" and validation_check_passed(row)
        ]
        if (not later and not required) or any(
            not row.get("path")
            or not (
                any(
                    check.get("path") == row["path"]
                    and (
                        row.get("verifier") in (None, "", "(none)")
                        or check.get("verifier") == row["verifier"]
                        or check.get("check_kind") in {"absence", "restoration"}
                    )
                    for check in passed
                )
                or any(
                    check.get("path") == row["path"]
                    and row.get("content_sha256") is not None
                    and check.get("content_sha256") == row["content_sha256"]
                    for check in restored
                )
            )
            for row in required
        ):
            unresolved.append(item)
    return unresolved


__all__ = [
    "ToolExecutionEvidence",
    "failed_validation_evidence",
    "inconclusive_validation_evidence",
    "successful_validation_evidence",
    "unresolved_validations",
    "validation_checks",
]

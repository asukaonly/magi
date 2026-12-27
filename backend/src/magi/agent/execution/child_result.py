"""Typed evidence returned from a bounded child agent run."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.tools import ToolResult
from pydantic import PrivateAttr

from .action_binding import ActionReceipt
from .child_preset import ChildRunPreset

if TYPE_CHECKING:
    from .function_calling.types import ExecutionOutcome

MAX_CHILD_RESULT_RECORDS = 500


class ForegroundDelivery(ToolResult):
    """Only the in-process coordinator can attach private observations to a delivery."""

    _reads: tuple[ActionReceipt, ...] = PrivateAttr(default=())

    @classmethod
    def completed(cls, data: dict[str, Any], reads: tuple[ActionReceipt, ...]) -> ForegroundDelivery:
        result = cls(success=True, data=data)
        result._reads = reads
        return result

    @property
    def observed_reads(self) -> tuple[ActionReceipt, ...]:
        return self._reads


@dataclass(frozen=True, slots=True)
class ChildFinding:
    title: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {"title": self.title, "detail": self.detail}

    @classmethod
    def from_dict(cls, value: Any) -> "ChildFinding | None":
        if not isinstance(value, dict):
            return None
        title = str(value.get("title") or "").strip()
        detail = str(value.get("detail") or "").strip()
        return cls(title=title, detail=detail) if title and detail else None


@dataclass(frozen=True, slots=True)
class ChildEvidence:
    path: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "detail": self.detail}

    @classmethod
    def from_dict(cls, value: Any) -> "ChildEvidence | None":
        if not isinstance(value, dict):
            return None
        path = str(value.get("path") or "").strip()
        detail = str(value.get("detail") or "").strip()
        return cls(path=path, detail=detail) if path and detail else None


@dataclass(frozen=True, slots=True)
class ChildArtifact:
    path: str
    operation: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "operation": self.operation}

    @classmethod
    def from_dict(cls, value: Any) -> "ChildArtifact | None":
        if not isinstance(value, dict):
            return None
        path = str(value.get("path") or "").strip()
        operation = str(value.get("operation") or "").strip()
        if not path or operation not in {"created", "modified", "deleted"}:
            return None
        return cls(path=path, operation=operation)


@dataclass(frozen=True, slots=True)
class ChildVerification:
    command: str
    status: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "command": self.command,
            "status": self.status,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "ChildVerification | None":
        if not isinstance(value, dict):
            return None
        command = str(value.get("command") or "").strip()
        status = str(value.get("status") or "").strip()
        detail = str(value.get("detail") or "").strip()
        if not command or status not in {"passed", "failed"} or not detail:
            return None
        return cls(command=command, status=status, detail=detail)


@dataclass(frozen=True, slots=True)
class ChildRunResult:
    """Validated result envelope returned to the parent loop as evidence."""

    summary: str
    result_status: str
    findings: tuple[ChildFinding, ...] = ()
    evidence: tuple[ChildEvidence, ...] = ()
    artifacts: tuple[ChildArtifact, ...] = ()
    verification: tuple[ChildVerification, ...] = ()
    records: tuple[dict[str, Any], ...] = ()
    gaps: tuple[str, ...] = ()
    next_steps: tuple[str, ...] = ()
    failure_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "result_status": self.result_status,
            "findings": [item.to_dict() for item in self.findings],
            "evidence": [item.to_dict() for item in self.evidence],
            "artifacts": [item.to_dict() for item in self.artifacts],
            "verification": [item.to_dict() for item in self.verification],
            "records": [dict(item) for item in self.records],
            "gaps": list(self.gaps),
            "next_steps": list(self.next_steps),
            "failure_reason": self.failure_reason,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ChildRunResult":
        return cls(
            summary=str(value.get("summary") or "").strip(),
            result_status=str(value.get("result_status") or "").strip(),
            findings=tuple(
                finding
                for raw in _list(value.get("findings"))
                if (finding := ChildFinding.from_dict(raw)) is not None
            ),
            evidence=tuple(
                evidence_item
                for raw in _list(value.get("evidence"))
                if (evidence_item := ChildEvidence.from_dict(raw)) is not None
            ),
            artifacts=tuple(
                artifact
                for raw in _list(value.get("artifacts"))
                if (artifact := ChildArtifact.from_dict(raw)) is not None
            ),
            verification=tuple(
                verification_item
                for raw in _list(value.get("verification"))
                if (verification_item := ChildVerification.from_dict(raw)) is not None
            ),
            records=tuple(dict(item) for item in _list(value.get("records")) if isinstance(item, dict)),
            gaps=_strings(value.get("gaps")),
            next_steps=_strings(value.get("next_steps")),
            failure_reason=str(value.get("failure_reason") or "").strip() or None,
        )


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(text for item in value if (text := str(item or "").strip()))


__all__ = [
    "ForegroundDelivery",
    "ChildArtifact",
    "ChildEvidence",
    "ChildFinding",
    "ChildRunResult",
    "ChildVerification",
    "MAX_CHILD_RESULT_RECORDS",
    "validate_child_result",
]


def child_delivery(preset: ChildRunPreset, outcome: ExecutionOutcome) -> ChildRunResult | None:
    """Bound child reports by the host receipt before either coordinator publishes them."""
    no_delivery = (
        outcome.status == "completed" and outcome.delivery_status == "none"
        and not outcome.effects.applied and not outcome.effects.uncertain
    )
    if not (outcome.succeeded or outcome.partially_delivered or no_delivery):
        return None
    child = validate_child_result(preset, outcome.content)
    if no_delivery:
        if child.result_status == "success" or not child.gaps:
            return None
        return ChildRunResult(
            result_status="failed", summary=child.gaps[0], gaps=child.gaps,
            next_steps=child.next_steps, failure_reason=outcome.rejection_reason,
        )
    if outcome.partially_delivered and child.result_status == "success":
        return replace(child, result_status="partial")
    return child


def validate_child_result(
    preset: ChildRunPreset,
    content: str,
) -> ChildRunResult:
    parsed = _parse_child_json(content)
    required = {
        "result_status",
        "summary",
        "findings",
        "evidence",
        "records",
        "gaps",
        "next_steps",
    }
    if preset is ChildRunPreset.WORKSPACE_WRITE:
        required.update({"artifacts", "verification"})
    if not required.issubset(parsed):
        raise ValueError("Child result is missing required fields")
    status = parsed.get("result_status")
    if not isinstance(status, str) or status not in {"success", "partial", "failed"}:
        raise ValueError("Child result_status must be success, partial, or failed")
    summary = parsed.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("Child result requires a non-empty summary")
    for name in ("findings", "evidence", "records", "gaps", "next_steps"):
        if not isinstance(parsed.get(name), list):
            raise ValueError(f"Child result field '{name}' must be a list")
    if len(parsed["records"]) > MAX_CHILD_RESULT_RECORDS:
        raise ValueError(
            f"Child result records cannot exceed {MAX_CHILD_RESULT_RECORDS} items"
        )
    _validate_objects(parsed["findings"], ChildFinding.from_dict, "finding")
    _validate_objects(parsed["evidence"], ChildEvidence.from_dict, "evidence")
    if any(not isinstance(item, dict) for item in parsed["records"]):
        raise ValueError("Child result records must contain JSON objects")
    _validate_strings(parsed["gaps"], "gaps")
    _validate_strings(parsed["next_steps"], "next_steps")
    if status == "failed" and (
        not isinstance(parsed.get("failure_reason"), str) or not parsed["failure_reason"].strip()
    ):
        raise ValueError("Failed child results require failure_reason")
    if preset is ChildRunPreset.WORKSPACE_WRITE:
        _validate_workspace_write_result(parsed)
    return ChildRunResult.from_dict(parsed)

def _validate_workspace_write_result(parsed: dict[str, Any]) -> None:
    artifacts = parsed.get("artifacts")
    verification = parsed.get("verification")
    if not isinstance(artifacts, list) or not isinstance(verification, list):
        raise ValueError("Workspace-write child result requires artifact and verification lists")
    _validate_objects(artifacts, ChildArtifact.from_dict, "artifact")
    _validate_objects(verification, ChildVerification.from_dict, "verification")
    if parsed["result_status"] not in {"success", "partial"}:
        return
    if not artifacts or not verification:
        raise ValueError(
            "Successful workspace-write child results require artifacts and verification"
        )
    result = ChildRunResult.from_dict(parsed)
    if any(item.status != "passed" for item in result.verification):
        raise ValueError("Successful workspace-write child results require passing verification")
    if result.result_status == "partial" and (not result.gaps or not result.next_steps):
        raise ValueError("Partial workspace-write results require gaps and next_steps")

def _parse_child_json(content: str) -> dict[str, Any]:
    stripped = str(content or "").strip()
    if not stripped:
        raise ValueError("Child run returned an empty response")
    value = json.loads(stripped)
    if not isinstance(value, dict):
        raise ValueError("Child result must be one JSON object")
    return value

def _validate_objects(values: list[Any], parser: Any, label: str) -> None:
    for index, value in enumerate(values):
        if parser(value) is None:
            raise ValueError(f"Child {label} {index} is invalid")


def _validate_strings(values: list[Any], field_name: str) -> None:
    if any(not isinstance(item, str) or not item.strip() for item in values):
        raise ValueError(f"Child result {field_name} must contain non-empty strings")

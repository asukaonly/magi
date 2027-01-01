"""Portable persistence values and deterministic row normalization."""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import IntEnum
from typing import TypeVar


_EnumT = TypeVar("_EnumT", bound="_LabeledIntEnum")


class _LabeledIntEnum(IntEnum):
    @property
    def label(self) -> str:
        return type(self)._labels()[self]

    @classmethod
    def from_value(cls: type[_EnumT], value: "_LabeledIntEnum | int | str") -> _EnumT:
        if isinstance(value, cls):
            return value
        if isinstance(value, int):
            return cls(value)
        normalized = str(value).strip().lower()
        if normalized.isdigit():
            return cls(int(normalized))
        try:
            return cls._labels_by_name()[normalized]
        except KeyError as exc:
            raise ValueError(f"Unsupported {cls.__name__}: {value}") from exc

    @classmethod
    def _labels(cls: type[_EnumT]) -> dict[_EnumT, str]:
        raise NotImplementedError

    @classmethod
    def _labels_by_name(cls: type[_EnumT]) -> dict[str, _EnumT]:
        return {label: item for item, label in cls._labels().items()}


class EvidenceStatus(_LabeledIntEnum):
    UNKNOWN = 1
    CLASSIFIED = 2
    CLASSIFICATION_ERROR = 3
    POLICY_ERROR = 4

    @classmethod
    def _labels(cls) -> dict["EvidenceStatus", str]:
        return {
            cls.UNKNOWN: "unknown",
            cls.CLASSIFIED: "classified",
            cls.CLASSIFICATION_ERROR: "classification_error",
            cls.POLICY_ERROR: "policy_error",
        }


class EvidenceClass(_LabeledIntEnum):
    UNKNOWN = 1
    USER_SELF_REPORT = 2
    ASSISTANT_QUOTE = 3
    ASSISTANT_TOOL_GROUNDED = 4
    ASSISTANT_FREEFORM = 5
    ASSISTANT_RUNTIME_DERIVATION = 6
    EXTERNAL_OBSERVATION = 7
    SYSTEM_RUNTIME = 8
    USER_UTTERANCE = 9
    USER_REQUEST = 10

    @classmethod
    def _labels(cls) -> dict["EvidenceClass", str]:
        return {
            cls.UNKNOWN: "unknown",
            cls.USER_SELF_REPORT: "user_self_report",
            cls.ASSISTANT_QUOTE: "assistant_quote",
            cls.ASSISTANT_TOOL_GROUNDED: "assistant_tool_grounded",
            cls.ASSISTANT_FREEFORM: "assistant_freeform",
            cls.ASSISTANT_RUNTIME_DERIVATION: "assistant_runtime_derivation",
            cls.EXTERNAL_OBSERVATION: "external_observation",
            cls.SYSTEM_RUNTIME: "system_runtime",
            cls.USER_UTTERANCE: "user_utterance",
            cls.USER_REQUEST: "user_request",
        }


class L1RetrievalScope(_LabeledIntEnum):
    NONE = 1
    FACT_AUTHORITATIVE = 2
    CONVERSATION_ONLY = 3
    AUDIT_ONLY = 4
    SOURCE_BACKLINK_ONLY = 5
    REVIEW_REQUIRED = 6

    @classmethod
    def _labels(cls) -> dict["L1RetrievalScope", str]:
        return {
            cls.NONE: "none",
            cls.FACT_AUTHORITATIVE: "fact_authoritative",
            cls.CONVERSATION_ONLY: "conversation_only",
            cls.AUDIT_ONLY: "audit_only",
            cls.SOURCE_BACKLINK_ONLY: "source_backlink_only",
            cls.REVIEW_REQUIRED: "review_required",
        }


USER_VISIBLE_L1_RETRIEVAL_SCOPES = tuple(
    scope.label for scope in L1RetrievalScope if scope != L1RetrievalScope.AUDIT_ONLY
)


class GraphScope(_LabeledIntEnum):
    NONE = 1
    FULL = 2

    @classmethod
    def _labels(cls) -> dict["GraphScope", str]:
        return {
            cls.NONE: "none",
            cls.FULL: "full",
        }


EVIDENCE_RULE_VERSION = 8


@dataclass(slots=True)
class EvidenceClassification:
    """Classification result used by memory evidence governance."""

    evidence_class: str
    reason_code: str
    speaker_role: str | None = None
    grounding_type: str | None = None
    semantic_owner: str | None = None
    originality_type: str | None = None
    source_event_ids: list[str] = field(default_factory=list)
    confidence: float = 1.0


@dataclass(slots=True)
class PolicyDecision:
    """Resolved write and retrieval policy for one classified evidence item."""

    allow_entity_extraction: bool
    allow_graph_write: bool
    allow_assertion_write: bool
    allow_snapshot_impact: bool
    l1_retrieval_scope: str
    graph_scope: str
    evidence_weight: float
    count_as_new_evidence: bool
    require_source_backlink: bool
    skip_reason: str | None = None


__all__ = [
    "EVIDENCE_RULE_VERSION",
    "EvidenceClass",
    "EvidenceClassification",
    "EvidenceStatus",
    "GraphScope",
    "L1RetrievalScope",
    "PolicyDecision",
    "USER_VISIBLE_L1_RETRIEVAL_SCOPES",
]

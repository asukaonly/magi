"""Classify event provenance. Only a bound claim can assert what a speaker meant."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ...events.explicit_memory import FORGET_MEMORY_INTERACTION_KIND
from ...events.recall_feedback import RECALL_FEEDBACK_INTERACTION_KIND
from ..event_contracts import MemoryDomain, MemoryEvent
from ..chat_learning import LOCAL_FEEDBACK_REASON, chat_learning_scope
from .models import EvidenceClass, EvidenceClassification

_HISTORY_IMPORT_DOCUMENT_EVENT_TYPE = "history_import.document"
_HISTORY_IMPORT_SOURCE = "history_import"


@dataclass(frozen=True)
class _ClassificationContext:
    """Normalized facts that rules match against.

    Encapsulates the small amount of pre-computation (lowercasing, trimming,
    grounding type derivation) so each rule body is a one-liner.
    """

    event: MemoryEvent
    author_role: str | None
    grounding_type: str | None
    semantic_owner: str | None
    content_type: str | None
    memory_domain: MemoryDomain
    interaction_kind: str | None
    user_authored_history: bool


@dataclass(frozen=True)
class _EvidenceRule:
    """One declarative classification rule.

    ``name`` becomes the ``reason_code`` on the resulting classification, so
    keep it stable across releases (it is part of the observability /
    backfill contract).
    """

    name: str
    evidence_class: EvidenceClass
    matches: Callable[[_ClassificationContext], bool]


def _is_user(ctx: _ClassificationContext) -> bool:
    return ctx.author_role == "user"


def _is_assistant(ctx: _ClassificationContext) -> bool:
    return ctx.author_role == "assistant"


# The event domain takes precedence over payload-declared authorship.
EVIDENCE_RULES: tuple[_EvidenceRule, ...] = (
    _EvidenceRule(
        name="runtime_domain",
        evidence_class=EvidenceClass.SYSTEM_RUNTIME,
        matches=lambda ctx: ctx.memory_domain == MemoryDomain.RUNTIME_TELEMETRY
        or ctx.author_role == "system",
    ),
    _EvidenceRule(
        name="assistant_runtime_derivation",
        evidence_class=EvidenceClass.ASSISTANT_RUNTIME_DERIVATION,
        matches=lambda ctx: _is_assistant(ctx) and ctx.content_type == "runtime_derivation",
    ),
    _EvidenceRule(
        name="external_source",
        evidence_class=EvidenceClass.EXTERNAL_OBSERVATION,
        matches=lambda ctx: ctx.author_role in {"external", "source"},
    ),
    _EvidenceRule(
        name="user_authored_history_archive",
        evidence_class=EvidenceClass.USER_SELF_REPORT,
        matches=lambda ctx: ctx.user_authored_history,
    ),
    _EvidenceRule(
        name="user_memory_withdrawal",
        evidence_class=EvidenceClass.USER_REQUEST,
        matches=lambda ctx: _is_user(ctx) and ctx.interaction_kind == FORGET_MEMORY_INTERACTION_KIND,
    ),
    _EvidenceRule(
        name="user_recall_feedback_interaction",
        evidence_class=EvidenceClass.USER_REQUEST,
        matches=lambda ctx: _is_user(ctx)
        and ctx.interaction_kind == RECALL_FEEDBACK_INTERACTION_KIND,
    ),
    _EvidenceRule(
        name="user_declined_learning",
        evidence_class=EvidenceClass.USER_REQUEST,
        matches=lambda ctx: _is_user(ctx) and ctx.event.source == "chat"
        and (ctx.event.metadata_json or {}).get("learning_declined") is True,
    ),
    _EvidenceRule(
        name=LOCAL_FEEDBACK_REASON,
        evidence_class=EvidenceClass.USER_REQUEST,
        matches=lambda ctx: _is_user(ctx) and ctx.event.source == "chat"
        and chat_learning_scope(ctx.event.metadata_json) in {"turn", "relationship"},
    ),
    _EvidenceRule(
        name="user_reply_feedback_instruction",
        evidence_class=EvidenceClass.USER_REQUEST,
        matches=lambda ctx: _is_user(ctx) and ctx.event.source == "chat"
        and chat_learning_scope(ctx.event.metadata_json) == "user",
    ),
    _EvidenceRule(
        name="assistant_content_type",
        evidence_class=EvidenceClass.ASSISTANT_TOOL_GROUNDED,
        matches=lambda ctx: _is_assistant(ctx) and ctx.content_type == "tool_result",
    ),
    _EvidenceRule(
        name="user_utterance",
        evidence_class=EvidenceClass.USER_UTTERANCE,
        matches=_is_user,
    ),
    _EvidenceRule(
        name="assistant_default",
        evidence_class=EvidenceClass.ASSISTANT_FREEFORM,
        matches=_is_assistant,
    ),
)


def classify_event_evidence(event: MemoryEvent) -> EvidenceClassification:
    """Apply the first verified provenance rule. Unknown authors have no authority."""
    ctx = _build_context(event)
    for rule in EVIDENCE_RULES:
        if rule.matches(ctx):
            return _build_classification(
                rule.evidence_class,
                reason_code=rule.name,
                ctx=ctx,
            )
    return _build_classification(
        EvidenceClass.UNKNOWN,
        reason_code="unverified_author",
        ctx=ctx,
    )


def _build_context(event: MemoryEvent) -> _ClassificationContext:
    author_role = _normalized(event.author_type)
    content_type = _normalized(event.content_type)
    metadata = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    return _ClassificationContext(
        event=event,
        author_role=author_role,
        grounding_type=_grounding_type(event, author_role, content_type),
        semantic_owner=_semantic_owner(author_role),
        content_type=content_type,
        memory_domain=event.memory_domain,
        interaction_kind=_normalized(metadata.get("interaction_kind")),
        user_authored_history=_is_user_authored_history(
            event,
            metadata=metadata,
            author_role=author_role,
        ),
    )


def _is_user_authored_history(
    event: MemoryEvent,
    *,
    metadata: dict[str, object],
    author_role: str | None,
) -> bool:
    history_import = metadata.get("history_import")
    history_metadata = history_import if isinstance(history_import, dict) else {}
    return bool(
        author_role == "user"
        and event.memory_domain == MemoryDomain.USER_AUTHORED
        and _normalized(event.source) == _HISTORY_IMPORT_SOURCE
        and event.event_type == _HISTORY_IMPORT_DOCUMENT_EVENT_TYPE
        and history_metadata.get("historical") is True
    )


def _build_classification(
    evidence_class: EvidenceClass,
    *,
    reason_code: str,
    ctx: _ClassificationContext,
) -> EvidenceClassification:
    return EvidenceClassification(
        evidence_class=evidence_class.label,
        reason_code=reason_code,
        speaker_role=ctx.author_role,
        grounding_type=ctx.grounding_type,
        semantic_owner=ctx.semantic_owner,
        originality_type="primary",
        source_event_ids=[],
    )


def _grounding_type(
    event: MemoryEvent,
    author_role: str | None,
    content_type: str | None,
) -> str | None:
    if author_role == "user":
        return "user_authored"
    if author_role == "assistant":
        if content_type == "tool_result":
            return "tool_grounded"
        if content_type == "runtime_derivation":
            return "runtime_derived"
        return "freeform_generated"
    if event.memory_domain == MemoryDomain.RUNTIME_TELEMETRY or author_role == "system":
        return "observed"
    if author_role in {"external", "source", "tool"}:
        return "observed"
    return "observed"


def _semantic_owner(author_role: str | None) -> str | None:
    if author_role == "user":
        return "user"
    if author_role == "assistant":
        return "assistant"
    if author_role in {"external", "source", "system", "tool"}:
        return "world"
    return None


def _normalized(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None

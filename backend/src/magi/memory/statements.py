"""Attributed statements derived only from already authorized original records."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
import json
import math
import sqlite3
from typing import Any, Literal

from .privacy_filter import parse_event_metadata, redact_cloud_egress_text
from .use_context import OWNER_PRIVATE, UseContext, current_use, native_chat, private_original

Basis = Literal["utterance", "self_report", "reported", "assistant_reply", "unattributed"]
Speaker = Literal["owner", "other", "assistant", "unknown"]


def _ref(kind: str, *parts: str) -> str:
    """Namespace source identities without exposing account, channel or speaker IDs."""
    digest = sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()
    return f"{kind}:{digest[:24]}"


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


@dataclass(frozen=True, slots=True)
class StatementKey:
    owner_id: str
    author_ref: str
    subject_ref: str | None
    visibility_scope: str


@dataclass(frozen=True, slots=True)
class Statement:
    """A statement's reference does not authorize another read or assert a lasting preference."""

    key: StatementKey
    event_id: str
    epistemic_basis: Basis
    confidential_hint: bool
    author_role: Speaker
    label: str | None = None
    valid_from: float | None = None
    valid_to: float | None = None

    def attribution(self) -> dict[str, Any]:
        """Keep the owner ID and actual source identifiers out of model-facing results."""
        return {
            "role": self.author_role,
            "author_ref": self.key.author_ref,
            "basis": self.epistemic_basis,
            **({"speaker": self.label} if self.label else {}),
            **({"subject_ref": self.key.subject_ref} if self.key.subject_ref else {}),
            **({"valid_from": self.valid_from} if self.valid_from is not None else {}),
            **({"valid_to": self.valid_to} if self.valid_to is not None else {}),
        }

    def applies_at(self, instant: float) -> bool:
        """Unscoped remarks remain quotable history, never standing instructions."""
        return (
            self.epistemic_basis in {"self_report", "reported"}
            and self.valid_from is not None and self.valid_to is not None
            and self.valid_from <= instant < self.valid_to
        )


@dataclass(frozen=True, slots=True)
class ReportedSubject:
    """Unique, active non-owner subject resolved for a single original."""

    entity_id: str
    valid_from: float | None
    valid_to: float | None


def reported_by_owner(owner_id: str, subject: ReportedSubject) -> dict[str, str]:
    """Match a governed projection to the same source-specific subject as its original."""
    return {"role": "owner", "author_ref": "owner", "basis": "reported",
            "subject_ref": _ref("person", owner_id, subject.entity_id)}


def private_statement(
    event: Mapping[str, Any], *, owner_id: str, subject: ReportedSubject | None = None,
) -> Statement | None:
    """Bind speaker provenance independently of who or what the text describes."""
    event_id = _text(event.get("event_id"))
    use = current_use()
    if (not owner_id or not event_id or event.get("user_id") != owner_id
            or event.get("deleted_at") is not None or not private_original(event, owner_id)
            or (use and not use.allows_event(event))):
        return None
    metadata = parse_event_metadata(event.get("metadata_json") or event.get("metadata"))
    imported = event.get("source") == "history_import"
    if not imported and not native_chat(event):
        return None
    role: Speaker = "unknown"
    label = None
    author = _ref("unbound", owner_id, event_id)
    if imported and "source_connection_id" not in metadata:
        history = metadata.get("history_import")
        if isinstance(history, Mapping) and history.get("historical") is True:
            speaker_id = _text(history.get("speaker_id"))
            source = _text(history.get("source_id"))
            session = _text(event.get("session_id"))
            recorded = history.get("source_role")
            if (event.get("author_type") == "user" and history.get("speaker_role") == "user"
                    and recorded in ("user", "unknown")):
                role = "owner"
            elif event.get("author_type") == "assistant" and recorded == "assistant":
                role = "assistant"
            elif (event.get("author_type") == "external" and recorded != "assistant"
                  and speaker_id and source and session):
                role = "other"
            if role not in ("owner", "unknown") and speaker_id and source and session:
                author = _ref("import", owner_id, source, session, speaker_id)
            if role != "unknown":
                name = " ".join(_text(history.get("speaker_name")).split())[:60]
                label = redact_cloud_egress_text(name)[0] or None
    elif not imported and event.get("author_type") == "user":
        role = "owner"
    elif not imported and event.get("author_type") == "assistant":
        # Identifying the persona requires a separate participation check.
        role = "assistant"

    if role == "owner":
        author = "owner"
    if (role != "owner" or event.get("correction_status") in ("later_corrected", "unknown")
            or (subject and subject.entity_id == f"user:{owner_id}")):
        subject = None
    basis: Basis = "reported" if subject else "utterance"
    if role == "assistant":
        basis = "assistant_reply"
    elif role == "unknown":
        basis = "unattributed"
    return Statement(
        StatementKey(owner_id, author, _ref("person", owner_id, subject.entity_id) if subject else None, OWNER_PRIVATE),
        event_id, basis, bool(event.get("confidential_hint") or metadata.get("confidential_hint")), role, label,
        subject.valid_from if subject else None, subject.valid_to if subject else None,
    )


def partition_statements(
    statements: Iterable[Statement], use: UseContext,
) -> dict[StatementKey, tuple[Statement, ...]]:
    """Partition before scoring or conflict handling. Repeated event IDs get one vote."""
    if not use.current():
        return {}
    private = use.permits_private(use.owner_id)
    if not private and not (
        use.purpose == "thread" and use.visibility_scope.startswith("thread:")
        and use.audience == use.visibility_scope and use.owner_id and use.sender_ref
    ):
        return {}
    buckets: dict[StatementKey, dict[str, Statement]] = defaultdict(dict)
    for row in statements:
        if (row.key.owner_id == use.owner_id and row.key.visibility_scope == use.visibility_scope
                and (private or not row.confidential_hint)):
            buckets[row.key].setdefault(row.event_id, row)
    return {key: tuple(values.values()) for key, values in buckets.items()}


def thread_scope(connection_id: str, thread_id: str) -> str:
    """Derive an audience from host-owned identifiers, never from display names."""
    if not connection_id.strip() or not thread_id.strip():
        raise ValueError("A visible thread requires a connection and thread ID")
    return _ref("thread", connection_id, thread_id)


@dataclass(frozen=True, slots=True)
class VisibleMessage:
    """Host snapshot of one visible message. No private lookup or membership inference."""

    owner_id: str
    scope: str
    message_id: str
    sender_id: str
    timestamp: float
    content: str
    subject_id: str | None = None
    valid_from: float | None = None
    valid_to: float | None = None
    confidential_hint: bool = False
    withdrawn: bool = False
    replaces: str | None = None


def visible_thread_input(
    use: UseContext, messages: Iterable[VisibleMessage], *, as_of: float, limit: int = 40,
) -> list[dict[str, Any]]:
    """Build a bounded, thread-only evidence window from the host's current snapshot."""
    if (use.purpose != "thread" or not use.visibility_scope.startswith("thread:")
            or not use.current() or use.audience != use.visibility_scope
            or not use.sender_ref or not use.owner_id or not math.isfinite(as_of)):
        return []
    visible: dict[str, VisibleMessage] = {}
    excluded: set[str] = set()
    replacements = []
    for row in messages:
        if (row.owner_id != use.owner_id or row.scope != use.visibility_scope
                or not row.message_id or not row.sender_id or row.confidential_hint
                or not math.isfinite(row.timestamp) or row.timestamp > as_of):
            continue
        if row.withdrawn or (row.message_id in visible and row != visible[row.message_id]):
            excluded.add(row.message_id)
        visible[row.message_id] = row
        if row.replaces:
            replacements.append(row)
    for change in replacements:
        previous = visible.get(change.replaces or "")
        if previous and previous.sender_id == change.sender_id and previous.timestamp <= change.timestamp:
            excluded.add(previous.message_id)
    records = []
    texts = {}
    for row in visible.values():
        if row.message_id in excluded or not row.content.strip():
            continue
        author = _ref("member", row.scope, row.sender_id)
        subject = _ref("member", row.scope, row.subject_id) if row.subject_id else None
        basis: Basis = "utterance" if not subject else ("self_report" if author == subject else "reported")
        ref = _ref("message", row.scope, row.message_id)
        texts[ref] = row
        records.append(Statement(
            StatementKey(row.owner_id, author, subject, row.scope), ref, basis, row.confidential_hint, "other",
            valid_from=row.valid_from, valid_to=row.valid_to,
        ))
    partitions = partition_statements(records, use)
    ordered = sorted(
        (item for group in partitions.values() for item in group),
        key=lambda item: (texts[item.event_id].timestamp, item.event_id),
    )
    return [{
        **item.attribution(), "ref": item.event_id, "text": texts[item.event_id].content,
        "occurred_at": texts[item.event_id].timestamp, "applies_now": item.applies_at(as_of),
    } for item in ordered[-max(1, min(limit, 80)):]]


async def scope_chat_originals(rows: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Keep private exchanges personal. An explicit archive read conveys no participation."""
    from .evidence.recall import requests_prior_reply

    use = current_use()
    if use is None or use.purpose not in {"chat", "lookup"}:
        return rows
    historical = use.purpose == "lookup" and not requests_prior_reply(query)
    admitted = []
    for row in rows:
        if not native_chat(row):
            admitted.append(row)
            continue
        if not use.allows_event(row):
            continue
        # No event metadata, source label or previous tool response can certify the speaker.
        if use.chat_receipt is not None:
            participation = await use.chat_receipt(row, use.persona_id)
        else:
            # An owner search outside a persona has no shared-history authority.
            participation = "archive_only" if historical and not use.persona_id else None
        if not participation or (participation != "current_persona" and not historical):
            continue
        if row.get("author_type") == "assistant":
            row["evidence_semantics"] = "historical_record"
            row["statement_attribution"] = {
                "role": "assistant", "basis": "assistant_reply",
                "participation": participation if use.state_enabled else "archive_only",
            }
        elif participation == "archive_only":
            row.setdefault("statement_attribution", {"role": "owner", "basis": "utterance"})
            row["statement_attribution"]["participation"] = "archive_only"
        admitted.append(row)
    await use.recheck()
    return admitted


async def annotate_statements(
    memory: Any, rows: list[dict[str, Any]], *, owner_id: str | None,
) -> None:
    """Attribute governed L1 evidence without adding a new fact, score or vote."""
    if not owner_id or not rows:
        return
    use = current_use()
    if use and not use.permits_private(owner_id):
        return
    candidates = []
    for row in rows:
        row.pop("statement_attribution", None)
        fact = private_statement(row, owner_id=owner_id)
        if fact:
            candidates.append((row, fact))
    if not candidates:
        return
    bindings: dict[str, tuple[str, float | None, float | None]] = {}
    reader = getattr(getattr(memory, "l2", None), "reported_subjects", None)
    ids = [s.event_id for row, s in candidates if s.author_role == "owner"
           and row.get("correction_status") not in {"later_corrected", "unknown"}]
    if callable(reader) and ids:
        try:
            bindings = await reader(user_id=owner_id, event_ids=ids)
        except (sqlite3.Error, RuntimeError, OSError):
            # A missing enrichment never changes who spoke.
            bindings = {}
    records = []
    for row, source in candidates:
        subject = bindings.get(source.event_id)
        if subject and source.author_role == "owner":
            attributed = private_statement(row, owner_id=owner_id, subject=ReportedSubject(*subject))
            if attributed:
                source = attributed
        records.append(source)
    if use:
        partitions = partition_statements(records, use)
        records = [item for values in partitions.values() for item in values]
    by_id = {item.event_id: item for item in records}
    for row, original in candidates:
        record = by_id.get(original.event_id)
        if not record:
            continue
        if row.get("source") == "history_import" or record.epistemic_basis == "reported":
            row["statement_attribution"] = record.attribution()
            row["evidence_semantics"] = "historical_record"


def attribution_label(event: Mapping[str, Any]) -> str:
    """Expose the speaker's role even when an import contains first-person quoted text."""
    ref = event.get("statement_attribution")
    if not isinstance(ref, dict):
        return ""
    return " ".join(str(value) for value in (
        ref.get("role"), ref.get("speaker"), ref.get("basis"), ref.get("author_ref"), ref.get("subject_ref"),
        ref.get("participation"),
    ) if value)

"""Projection helpers that turn raw retrieval payloads into answer-facing contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from magi_plugin_sdk.capabilities import RecallStatus

from .evidence.recall import AMBIGUOUS_PERSON_REFERENCE, PERSON_CHECK_INCOMPLETE
from .fact_guidance import FactLimit, assess_recall

from .answering.window import ANCHOR_EXCEEDS_WINDOW
from .hybrid_retrieval.models import HistoricalRecallPayload, RetrievalPayload, RetrievalQuery
from .retrieval_projection_findings import build_findings as _build_findings
from .retrieval_projection_refs import (
    build_asset_refs as _build_asset_refs,
    build_entity_refs as _build_entity_refs,
    selected_originals,
)
from .retrieval_projection_summary import (
    build_summary as _build_summary,
    derive_status as _derive_status,
)


@dataclass(frozen=True)
class _ProjectionParts:
    findings: list[dict[str, Any]]
    entity_refs: list[dict[str, Any]]
    asset_refs: list[dict[str, Any]]
    structured_results: list[dict[str, Any]]
    source_layers: list[str]


def project_historical_recall(
    *,
    payload: RetrievalPayload,
    request: RetrievalQuery,
    canonical_names: dict[str, str] | None = None,
) -> HistoricalRecallPayload:
    """Project a raw retrieval payload into an answer-facing recall contract.

    A missing catalog has no authorized names. The same projection rules
    apply to an empty or partially populated catalog.

    Callers resolve untrusted query fields at intake. Projection reads the
    original controls, including exact reads and conversation constraints.
    """
    if payload.dialogue == "unanchored_reply":
        return HistoricalRecallPayload(
            status="ambiguous", query_mode=payload.mode_for(request),
            summary="No search was run. Ask which conversation, topic or date identifies the reply.",
            insufficient_evidence=True,
            coverage={"kind": "partial", "reason": "missing_conversation_anchor", "can_claim_total": False},
            answering_hints={"must_not_claim_absence": True, "prefer_direct_findings": False},
        )
    if payload.trace.get(PERSON_CHECK_INCOMPLETE):
        return HistoricalRecallPayload(
            status="incomplete", query_mode=payload.mode_for(request),
            summary="The person check could not be completed. Do not infer an identity or use a record.",
            insufficient_evidence=True,
            coverage={"kind": "partial", "reason": PERSON_CHECK_INCOMPLETE, "can_claim_total": False},
            answering_hints={"must_not_claim_absence": True, "can_claim_total": False},
        )
    if payload.trace.get(AMBIGUOUS_PERSON_REFERENCE):
        ids = payload.trace.get("person_introduction_event_ids") or []
        introductions = RetrievalPayload(
            l1_events=[row for row in payload.l1_events if row.get("event_id") in ids],
            resolved_mode=payload.resolved_mode, trace=payload.trace,
        )
        findings, _ = _build_findings(introductions, request, canonical_names)
        return HistoricalRecallPayload(
            status="ambiguous", query_mode=payload.mode_for(request),
            summary="Several people share this name. Clarify the person before using a record.",
            findings=findings,
            insufficient_evidence=True,
            coverage={"kind": "partial", "reason": AMBIGUOUS_PERSON_REFERENCE, "can_claim_total": False},
            answering_hints={
                "must_not_claim_absence": True, "prefer_direct_findings": False, "can_claim_total": False,
                "fact_guidance": {"strategy": "clarify", "facts": [], "missing": ["identity_uncertain"]},
            },
        )
    if payload.trace.get(ANCHOR_EXCEEDS_WINDOW):
        return HistoricalRecallPayload(
            status="ambiguous", query_mode=payload.mode_for(request),
            summary="The highest-ranked evidence exceeds the model input budget. Narrow the question to retrieve it.",
            insufficient_evidence=True,
            coverage={"kind": "partial", "reason": ANCHOR_EXCEEDS_WINDOW, "can_claim_total": False},
            answering_hints={"must_not_claim_absence": True, "prefer_direct_findings": False, "can_claim_total": False},
        )
    parts = _build_projection_parts(
        payload=payload,
        request=request,
        canonical_names=canonical_names or {},
    )

    assessment = None if payload.dialogue or parts.structured_results else assess_recall(
        request, payload.trace, parts.findings, events=payload.l1_events, order=True,
    )
    rejection = assessment.limit if assessment else None
    status = _projection_status(parts.structured_results, parts.findings)
    incomplete = payload.trace.get("assertion_semantic_incomplete") is True
    if incomplete and status == "not_found":
        status = "ambiguous"
    summary = _projection_summary(
        structured_results=parts.structured_results,
        findings=parts.findings,
        query=request.query,
        status=status,
    )
    coverage = _build_coverage(
        structured_results=parts.structured_results,
        finding_count=len(parts.findings),
        status=status,
    )
    if incomplete:
        coverage.update(kind="partial", can_claim_total=False, reason="assertion_semantic_incomplete")
        if not parts.findings and not parts.structured_results:
            summary = "这次记忆检索尚未完成，暂时无法确认是否存在相关记录。"

    archive = payload.trace.get("archive_coverage")
    if isinstance(archive, dict):
        coverage["archive_coverage"] = {key: value for key, value in archive.items() if key != "next_cursor"}
        if archive.get("status") != "complete" and not parts.structured_results:
            coverage.update(kind="partial", can_claim_total=False, total_count=None)
            if not parts.findings:
                incomplete = True
                status = "ambiguous"
                coverage["reason"] = archive.get("reason") or "incomplete_archive_search"
                summary = "Historical coverage is incomplete. Continue or retry the search before inferring absence."
    if not parts.structured_results and (reason := payload.trace.get("structured_recall_incomplete")):
        coverage.update(kind="partial", can_claim_total=False, total_count=None, reason=reason)
        if not parts.findings:
            incomplete = True
            status = "ambiguous"
            summary = "The structured search was incomplete. No exact total or absence can be established."
    if payload.trace.get("local_retrieval_incomplete"):
        incomplete = True
        status = "ambiguous"
        coverage.update(kind="partial", can_claim_total=False, total_count=None, reason="local_retrieval_timeout")
        summary = "Local memory search timed out. Retry the search before inferring absence."
    hints = _answering_hints(coverage)
    if dialogue := payload.dialogue:
        hints["dialogue_target"] = dialogue
    if any(item.get("evidence_semantics") == "stated_plan" for item in parts.findings):
        hints["stated_plan_scope"] = (
            "Report only the plans the user mentioned. Do not infer that they are still current, "
            "booked, scheduled as reminders or completed."
        )
    if named_subject_unconfirmed(payload, parts.findings, parts.structured_results):
        rejection = FactLimit.SUBJECT
    if rejection and not incomplete:
        incomplete = True
        summary = rejection.project(hints)

    return HistoricalRecallPayload(
        status=status,
        query_mode=payload.mode_for(request),
        summary=summary,
        findings=parts.findings,
        entity_refs=parts.entity_refs,
        asset_refs=parts.asset_refs,
        insufficient_evidence=status == "not_found" or incomplete,
        fact_limit=rejection.value if rejection else None,
        answering_hints=hints,
        provenance=_provenance(payload, parts.findings, parts.source_layers),
        coverage=coverage,
        structured_results=parts.structured_results,
    )


def named_subject_unconfirmed(
    payload: RetrievalPayload, findings: list[dict[str, Any]], structured: list[dict[str, Any]],
) -> bool:
    """Check the released findings, after source, visibility and pagination restrictions."""
    subject_events = payload.trace.get("named_fact_subject_event_ids")
    if not isinstance(subject_events, list) or structured or not findings:
        return False
    return all(
        finding.get("kind") == "event" and finding.get("memory_ref") not in subject_events
        for finding in findings
    )


def _build_projection_parts(
    *,
    payload: RetrievalPayload,
    request: RetrievalQuery,
    canonical_names: dict[str, str],
) -> _ProjectionParts:
    findings, dropped_unresolved = _build_findings(
        payload, request, canonical_names
    )
    _record_dropped_unresolved(payload, dropped_unresolved)
    entity_refs = _build_entity_refs(
        payload,
        canonical_names=canonical_names,
    )
    asset_refs = _build_asset_refs(selected_originals(payload.l1_events, findings))
    structured_results = list(payload.structured_results or [])
    source_layers = _unique_in_order(item["source_layer"] for item in findings)

    return _ProjectionParts(
        findings=findings,
        entity_refs=entity_refs,
        asset_refs=asset_refs,
        structured_results=structured_results,
        source_layers=source_layers,
    )


def _record_dropped_unresolved(payload: RetrievalPayload, dropped_count: int) -> None:
    if dropped_count > 0:
        payload.trace["dropped_unresolved_entity_count"] = dropped_count


def _projection_status(
    structured_results: list[dict[str, Any]], findings: list[dict[str, Any]]
) -> RecallStatus:
    return "found" if structured_results else _derive_status(findings)


def _projection_summary(
    *,
    structured_results: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    query: str,
    status: str,
) -> str:
    if structured_results:
        return _build_structured_summary(structured_results[0])
    return _build_summary(
        findings=findings,
        query=query,
        status=status,
    )


def _answering_hints(coverage: dict[str, Any]) -> dict[str, Any]:
    return {
        "must_not_guess_when_empty": True,
        "prefer_direct_findings": True,
        "can_claim_total": bool(coverage.get("can_claim_total")),
        "must_not_claim_absence": coverage.get("kind") != "exhaustive",
    }


def _provenance(
    payload: RetrievalPayload,
    findings: list[dict[str, Any]],
    source_layers: list[str],
) -> dict[str, Any]:
    return {
        "primary_count": int(payload.trace.get("primary_count") or len(findings)),
        "source_layers": source_layers,
    }


def _unique_in_order(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        normalized = str(value).strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        ordered.append(normalized)
    return ordered


def _build_coverage(
    *,
    structured_results: list[dict[str, Any]],
    finding_count: int,
    status: str,
) -> dict[str, Any]:
    if structured_results:
        coverage = dict(structured_results[0].get("coverage") or {})
        coverage.setdefault("kind", "unknown")
        coverage.setdefault("can_claim_total", False)
        return coverage
    return {
        "kind": "sample" if status == "found" else "unknown",
        "can_claim_total": False,
        "returned_count": finding_count,
        "source": "generic_recall",
    }


def _build_structured_summary(result: dict[str, Any]) -> str:
    coverage = result.get("coverage")
    if isinstance(coverage, dict) and coverage.get("can_claim_total") is False:
        return "Structured evidence is incomplete. No exact total is available."
    summary = result.get("summary")
    if not isinstance(summary, dict):
        return "Structured memory result found."
    domain = str(result.get("domain") or "memory")
    if domain == "photo":
        session_count = int(summary.get("session_count") or 0)
        photo_count = int(summary.get("photo_count") or 0)
        return (
            "Structured photo recall found " f"{session_count} sessions and {photo_count} photos."
        )
    return "Structured memory result found."

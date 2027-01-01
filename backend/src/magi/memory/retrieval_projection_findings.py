"""Finding projection helpers for historical recall payloads.

All memory layers are projected into a unified candidate list, scored by
a quality signal (confidence / retrieval score) plus a soft mode-preference
bonus, then sorted.  This replaces the previous per-mode if-else hard
selection that discarded useful cross-layer evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .entity_display import catalog_name_for, parse_entity_id, resolve_entity_label
from .evidence.recall import event_role, is_echo_finding
from .hybrid_retrieval.mode_registry import MODE_REGISTRY
from .hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from .hybrid_retrieval.result_fusion import preserve_l1_rerank_window
from .l2.assertion_display import assertion_target_text, assertion_value_options

# Every nonempty layer competes with positive weight, subject to the total finding limit.
_LAYER_QUOTA_FLOOR = 1


_CONFIDENCE_FLOOR = 0.35

_PREDICATE_BONUS: dict[str, dict[str, dict[str, float]]] = {
    "positive": {
        "creator": {"FOLLOWS": 0.25, "LIKES": 0.10, "INTERESTED_IN": 0.05, "DISLIKES": 0.00},
        "place": {"LIKES": 0.20, "VISITED": 0.15, "DISLIKES": 0.00},
        "topic": {"INTERESTED_IN": 0.30, "LIKES": 0.10, "DISLIKES": 0.00},
        "software": {"LIKES": 0.20, "USES": 0.15, "DISLIKES": 0.00},
    },
    "negative": {
        "_default": {
            "DISLIKES": 0.25,
            "LIKES": 0.05,
            "INTERESTED_IN": 0.03,
            "FOLLOWS": 0.00,
            "USES": 0.00,
            "VISITED": 0.00,
        },
    },
}


@dataclass(slots=True)
class _ProjectedFindings:
    candidates: list[dict[str, Any]]
    projection_dropped: list[dict[str, Any]]
    relationship_dropped: int
    assertion_dropped: int

    @property
    def dropped_count(self) -> int:
        return self.relationship_dropped + self.assertion_dropped


def _chat_requested(request: RetrievalQuery, payload: RetrievalPayload) -> bool:
    return request.include_conversation or payload.dialogue is not None


def build_findings(
    payload: RetrievalPayload,
    request: RetrievalQuery,
    canonical_names: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Build a ranked list of findings from all memory layers.

    Layer preference is a soft bonus after evidence selection.

    The drop count reports L2 rows that could not be projected safely.
    """
    mode = payload.mode_for(request)
    projected = _project_payload_findings(
        payload=payload,
        request=request,
        mode=mode,
        canonical_names=canonical_names or {},
    )
    _score_projected_findings(projected.candidates, payload=payload, request=request, mode=mode)
    candidates = projected.candidates if request.read_event_id else _drop_echo_findings(projected.candidates, request=request)
    l1_backends = {
        str(event["event_id"]): event["reranker_backend"]
        for event in payload.l1_events
        if isinstance(event, dict) and event.get("event_id") and event.get("reranker_backend")
    }
    selected, quota_trace = _select_findings_by_layer_quota(
        candidates, mode=mode, limit=request.limit, l1_backends=l1_backends,
        preserve_l1_order=bool(payload.trace.get("ordered_l1_evidence")),
    )
    payload.trace["projection_budget"] = {"candidates": len(candidates), "limit": request.limit, "selected": len(selected)}
    _attach_finding_topics(selected)
    _attach_conversation_evidence(selected, payload=payload, request=request, mode=mode)
    _record_projection_trace(
        payload=payload,
        projection_dropped=projected.projection_dropped,
        mode=mode,
        quota_trace=quota_trace,
    )
    return selected, projected.dropped_count


def _attach_conversation_evidence(
    findings: list[dict[str, Any]], *, payload: RetrievalPayload, request: RetrievalQuery, mode: str,
) -> None:
    for finding in findings:
        if finding.get("kind") != "event":
            continue
        event_id = str(finding.get("feedback_ref") or "").removeprefix("event:")
        bundles = [bundle for bundle in payload.l1_evidence_bundles if event_id in bundle.get("hit_event_ids", [])]
        if not bundles:
            continue
        rows = bundles[0].get("answer_events", [])
        if any(bundle.get("linked_chat") for bundle in bundles):
            unique = {row["event_id"]: row for bundle in bundles
                      for row in bundle.get("answer_events", []) if row.get("event_id")}
            rows = sorted(unique.values(), key=lambda row: float(row.get("timestamp") or 0))
        context = _drop_echo_findings(_project_events(
            rows, mode=mode, include_conversation=_chat_requested(request, payload),
        ), request=request)
        if context:
            finding["conversation_context"] = context
            ids = {str(item.get("feedback_ref") or "").removeprefix("event:") for item in context}
            finding["timeline"] = [item for item in payload.l1_timeline_summary
                if set(item.get("supporting_event_ids") or []) <= ids]


def _project_payload_findings(
    *,
    payload: RetrievalPayload,
    request: RetrievalQuery,
    mode: str,
    canonical_names: dict[str, str],
) -> _ProjectedFindings:
    projection_dropped: list[dict[str, Any]] = []
    candidates = _project_events(
        payload.l1_events,
        mode=mode,
        include_conversation=_chat_requested(request, payload),
        dropped_sink=projection_dropped,
    )
    rel_findings, rel_dropped = _project_relationships(
        payload.l2_relationships, canonical_names, user_id=request.user_id,
    )
    asrt_findings, asrt_dropped = _project_assertions(payload.l2_assertions, canonical_names)
    candidates.extend(rel_findings)
    candidates.extend(asrt_findings)
    candidates.extend(_project_experiences(payload.l2_experiences))
    candidates.extend(_project_reflections(payload.l3_reflections))
    candidates.extend(_project_procedures(payload.l4_procedures))
    return _ProjectedFindings(
        candidates=candidates,
        projection_dropped=projection_dropped,
        relationship_dropped=rel_dropped,
        assertion_dropped=asrt_dropped,
    )


def _score_projected_findings(
    candidates: list[dict[str, Any]],
    *,
    payload: RetrievalPayload,
    request: RetrievalQuery,
    mode: str,
) -> None:
    answer_kind = _infer_answer_kind(payload=payload, request=request)
    polarity = _infer_query_polarity(request.query)
    for candidate in candidates:
        _attach_score(candidate, mode=mode, answer_kind=answer_kind, polarity=polarity)


def _drop_echo_findings(
    candidates: list[dict[str, Any]],
    *,
    request: RetrievalQuery,
) -> list[dict[str, Any]]:
    echo_texts = [request.query]
    if request.exclude_user_text:
        echo_texts.append(request.exclude_user_text)
    return [
        candidate
        for candidate in candidates
        if not any(is_echo_finding(candidate, text) for text in echo_texts if text)
    ]


def _select_findings_by_layer_quota(
    candidates: list[dict[str, Any]],
    *,
    mode: str,
    limit: int,
    l1_backends: dict[str, str],
    preserve_l1_order: bool,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    quota = MODE_REGISTRY[mode].layer_quota
    by_layer: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        by_layer.setdefault(str(candidate.get("source_layer") or "L1"), []).append(candidate)

    for layer, items in by_layer.items():
        if layer == "L1" and preserve_l1_order:
            continue
        items.sort(key=lambda x: float(x.get("_score", 0.0)), reverse=True)
        if layer == "L1" and l1_backends:
            preserve_l1_rerank_window(items, lambda item: l1_backends.get(item.get("memory_ref", "")))
    quota_trace = {layer: 0 for layer in by_layer}
    for _ in range(max(0, min(limit, len(candidates)))):
        available = [layer for layer, items in by_layer.items() if quota_trace[layer] < len(items)]
        if not available:
            break
        # Weighted allocation preserves mode preferences and reuses empty-layer slots.
        layer = min(available, key=lambda layer: (quota_trace[layer] + 1) / max(_LAYER_QUOTA_FLOOR, quota.get(layer, 0)))
        by_layer[layer][quota_trace[layer]]["_rank"] = sum(quota_trace.values())
        quota_trace[layer] += 1
    selected = [item for layer, items in by_layer.items() for item in items[:quota_trace[layer]]]
    return selected, quota_trace


def _attach_finding_topics(findings: list[dict[str, Any]]) -> None:
    for finding in findings:
        finding["topic"] = _derive_finding_topic(finding)


def _record_projection_trace(
    *,
    payload: RetrievalPayload,
    projection_dropped: list[dict[str, Any]],
    mode: str,
    quota_trace: dict[str, int],
) -> None:
    if projection_dropped:
        payload.trace["projection_filter"] = {
            "dropped": projection_dropped,
            "count": len(projection_dropped),
        }
    payload.trace["layer_quota"] = {"mode": mode, "kept_per_layer": quota_trace}


# ---------------------------------------------------------------------------
# Human-readable topic synthesis
# ---------------------------------------------------------------------------

_TOPIC_MAX_CHARS = 14
_TOPIC_TRAILING_ELLIPSIS = "…"


def _derive_finding_topic(finding: dict[str, Any]) -> str:
    """Return a short, UI-friendly label that names what was recalled.

    The chat shell renders this on the assistant bubble's "called memories"
    row. We optimize for *the most concrete object* of each finding rather
    than just truncating the long-form statement, so users can scan the row
    and recognize the topic at a glance ("哈基米", "锤子手机情怀") instead
    of seeing the raw subject-predicate-object form.
    """
    kind = str(finding.get("kind") or "").strip()
    if kind == "relationship":
        candidate = str(finding["target"])
    elif kind == "assertion":
        candidate = str(finding["target"] or finding["value"])
    elif kind == "experience":
        candidate = _extract_experience_topic(finding)
    elif kind == "procedure":
        candidate = _extract_procedure_topic(finding)
    else:
        candidate = str(finding.get("statement") or "").strip()
    return _truncate_topic(candidate)


def _extract_experience_topic(finding: dict[str, Any]) -> str:
    return str(finding.get("title") or finding.get("statement") or "").strip()


def _extract_procedure_topic(finding: dict[str, Any]) -> str:
    statement = str(finding.get("statement") or "").strip()
    return statement


def _truncate_topic(text: str) -> str:
    normalized = " ".join(str(text or "").split())
    if not normalized:
        return ""
    if len(normalized) <= _TOPIC_MAX_CHARS:
        return normalized
    return normalized[: _TOPIC_MAX_CHARS - 1].rstrip() + _TOPIC_TRAILING_ELLIPSIS


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def _attach_score(
    finding: dict[str, Any],
    *,
    mode: str,
    answer_kind: str,
    polarity: str,
) -> None:
    kind = str(finding.get("kind") or "event")

    raw_confidence = float(finding.get("confidence") or 0.0)
    retrieval_score = float(finding.get("_retrieval_score") or 0.0)

    if kind == "event":
        base = retrieval_score if retrieval_score > 0 else max(raw_confidence, 0.3)
    elif kind == "experience":
        base = retrieval_score if retrieval_score > 0 else max(raw_confidence, 0.5)
    elif kind == "assertion":
        base = retrieval_score
    elif kind == "procedure":
        base = max(raw_confidence, 0.3)
    else:
        base = max(raw_confidence, 0.1)

    if base < _CONFIDENCE_FLOOR:
        base *= 0.5

    mode_bonus = MODE_REGISTRY[mode].kind_bonus.get(kind, 0.0)

    predicate_bonus = 0.0
    if kind == "relationship":
        predicate_upper = str(finding["predicate"]).upper()
        if polarity == "negative":
            predicate_bonus = (
                _PREDICATE_BONUS["negative"].get("_default", {}).get(predicate_upper, 0.0)
            )
        else:
            predicate_bonus = (
                _PREDICATE_BONUS["positive"].get(answer_kind, {}).get(predicate_upper, 0.0)
            )

    finding["_score"] = base + mode_bonus + predicate_bonus


# ---------------------------------------------------------------------------
# Per-layer projection helpers
# ---------------------------------------------------------------------------


def _feedback_ref(
    kind: str,
    item: dict[str, Any],
    *identity_fields: str,
) -> str | None:
    """Return an opaque, stable identity for turn-local recall feedback."""

    for field_name in identity_fields:
        identity = str(item.get(field_name) or "").strip()
        if identity:
            return f"{kind}:{identity}"
    return None


def _project_relationships(
    items: list[dict[str, Any]],
    canonical_names: dict[str, str],
    *,
    user_id: str | None,
) -> tuple[list[dict[str, Any]], int]:
    """Project only relationships with two readable endpoints."""
    findings: list[dict[str, Any]] = []
    dropped = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        subject_id = str(item.get("subject_id") or "").strip()
        object_id = str(item.get("object_id") or "").strip()
        subject = resolve_entity_label(subject_id, canonical_names, item.get("subject"))
        object_value = resolve_entity_label(object_id, canonical_names, item.get("object"))
        predicate = str(item.get("predicate") or "").strip()
        if not subject or not predicate or not object_value:
            dropped += 1
            continue
        finding: dict[str, Any] = {
            "kind": "relationship",
            "statement": f"{subject.text} {predicate} {object_value.text}",
            "subject": subject.text,
            "subject_is_owner": bool(user_id) and subject_id == f"user:{user_id}",
            "predicate": predicate,
            "target": object_value.text,
            "target_slug_type": object_value.slug_type,
            "source_layer": "L2",
            "confidence": item.get("confidence"),
            "status": item.get("status"),
            "occurred_at": item.get("first_observed_at"),
            "updated_at": item.get("updated_at"),
            "_retrieval_score": float(item.get("_fusion_score") or item.get("confidence") or 0.0),
        }
        if item.get("statement_attribution"):
            finding["attribution"] = item["statement_attribution"]
        feedback_ref = _feedback_ref("relationship", item, "triple_id", "id")
        if feedback_ref is not None:
            finding["feedback_ref"] = feedback_ref
        evidence_text = str(item.get("evidence_text") or "").strip()
        if evidence_text:
            finding["evidence_text"] = evidence_text
        findings.append(finding)
    return findings, dropped


def _project_assertions(
    items: list[dict[str, Any]],
    canonical_names: dict[str, str],
) -> tuple[list[dict[str, Any]], int]:
    """Project L2 assertions into findings.

    Returns ``(findings, dropped_count)``.

    Controlled preferences require both a valid stance and a governed target.
    An entity identifier or a placeholder cannot stand in for that target.
    """
    findings: list[dict[str, Any]] = []
    dropped = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        subject = resolve_entity_label(
            str(item.get("entity_id") or "").strip(), canonical_names, item.get("subject"),
        )
        predicate = _assertion_predicate(item)
        target = _assertion_target(item, canonical_names)
        choices = assertion_value_options(item)
        value = str(item.get("trait_value") or "").strip() if choices else _assertion_value(item, target)
        if (choices and value not in choices) or (not target and (choices or item.get("target_entity_id"))):
            dropped += 1
            continue
        if not subject or not predicate or not value:
            dropped += 1
            continue
        findings.append(_assertion_finding(
            item, subject=subject.text, predicate=predicate, value=value, target=target,
        ))
    return findings, dropped


def _assertion_predicate(item: dict[str, Any]) -> str:
    return str(
        item.get("predicate") or item.get("trait_name") or item.get("trait_family") or ""
    ).strip()


def _assertion_value(item: dict[str, Any], target: str) -> str:
    return (
        str(item.get("claim") or "").strip()
        or str(item.get("content") or "").strip()
        or str(item.get("trait_value") or "").strip()
        or (target if item.get("target_entity_id") else "")
    )


def _assertion_target(
    item: dict[str, Any],
    canonical_names: dict[str, str],
) -> str:
    """Resolve the fact object independently of its scalar or polarity value."""
    if target_id := item.get("target_entity_id"):
        return catalog_name_for(str(target_id).strip(), canonical_names) or ""
    return assertion_target_text(item)


def _assertion_finding(
    item: dict[str, Any],
    *,
    subject: str,
    predicate: str,
    value: str,
    target: str,
) -> dict[str, Any]:
    statement = f"{subject} {predicate}: {value}"
    if target and target != value:
        statement += f"; target: {target}"
    finding = {
        "kind": "assertion",
        "statement": statement,
        "subject": subject,
        "predicate": predicate,
        "value": value,
        "target": target,
        "source_layer": "L2",
        "confidence": item.get("confidence") or item.get("confidence_score"),
        "status": item.get("validation_state") or item.get("status"),
        "occurred_at": item.get("created_at"),
        "updated_at": item.get("updated_at") or item.get("last_validated_at"),
        "_retrieval_score": float(
            item["_fusion_score"] if item.get("_fusion_score") is not None
            else item.get("confidence") or item.get("confidence_score") or 0.0
        ),
    }
    if item.get("statement_attribution"):
        finding["attribution"] = item["statement_attribution"]
    for field in (
        "natural_summary", "valid_from", "valid_to", "expires_at", "temporal_scope",
        "scope", "evidence_events", "source_domain", "inference_depth", "authority_ref",
    ):
        if item.get(field) is not None:
            finding[field] = item[field]
    feedback_ref = _feedback_ref("assertion", item, "assertion_id", "id")
    if feedback_ref is not None:
        finding["feedback_ref"] = feedback_ref
    return finding


def _project_experiences(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("user_label") or item.get("title") or "").strip()
        note = str(item.get("user_note") or "").strip()
        generated = "" if note or item.get("review_rejected") else str(item.get("magi_interpretation") or "").strip()
        interpretation = f"[user note] {note}" if note else (f"[generated] {generated}" if generated else "")
        if title and interpretation:
            statement = f"{title}：{interpretation}"
        else:
            statement = title or interpretation
        if not statement:
            continue
        finding = {
            "kind": "experience",
            "statement": statement,
            "title": title,
            "source_layer": "L2",
            "user_annotations": [{"kind": "note", "text": note}] if note else [],
            "generated_interpretation": generated or None,
            "experience_id": item.get("experience_id"),
            "ranking": {"narrative_score": item.get("narrative_score"), "relevance": item.get("_retrieval_score")},
            "status": item.get("status") or "active",
            "occurred_at": item.get("time_start"),
            "updated_at": item.get("updated_at") or item.get("time_end"),
            "source_episode_ids": list(item.get("source_episode_ids") or []),
            "source_event_ids": list(item.get("source_event_ids") or []),
            "_retrieval_score": float(
                item.get("_retrieval_score") or item.get("narrative_score") or 0.0
            ),
        }
        feedback_ref = _feedback_ref("experience", item, "experience_id", "id")
        if feedback_ref is not None:
            finding["feedback_ref"] = feedback_ref
        findings.append(finding)
    return findings


def _project_events(
    items: list[dict[str, Any]],
    *,
    mode: str,
    include_conversation: bool,
    dropped_sink: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    historical = MODE_REGISTRY[mode].historical_events
    for item in items:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or item.get("summary") or "").strip()
        if not content:
            continue
        role = event_role(item, historical=historical, include_conversation=include_conversation)
        if role is None:
            if dropped_sink is not None:
                dropped_sink.append(
                    {
                        "event_id": item.get("event_id"),
                        "evidence_class": _normalized(item.get("evidence_class")) or "unknown",
                        "reason": "evidence_scope",
                    }
                )
            continue
        finding = {
            "kind": "event",
            "statement": content,
            "source": item.get("source"),
            "source_layer": "L1",
            "confidence": item.get("score"),
            "status": "active",
            "occurred_at": item.get("timestamp"),
            "updated_at": item.get("timestamp") or item.get("created_at"),
            "_retrieval_score": float(item.get("score") or item.get("retrieval_score") or 0.0),
        }
        attribution = item.get("statement_attribution")
        if attribution:
            finding["attribution"] = attribution
        for field in ("author_type", "evidence_class", "chat_relation", "chat_direction"):
            value = _normalized(item.get(field))
            if value:
                finding[field] = value
        evidence_semantics = str(item.get("evidence_semantics") or "").strip()
        if item.get("retrieval_source") == "archive_lead":
            finding["evidence_semantics"] = "archive_lead"
        elif role == "history":
            finding["evidence_semantics"] = "historical_record"
        elif evidence_semantics:
            finding["evidence_semantics"] = evidence_semantics
        elif role == "candidate":
            finding["evidence_semantics"] = "user_utterance"
        correction_status = str(item.get("correction_status") or "").strip()
        if correction_status:
            finding["correction_status"] = correction_status
        event_id = item.get("event_id")
        if isinstance(event_id, str) and event_id.strip():
            finding["feedback_ref"] = f"event:{event_id}"
            finding["memory_ref"] = event_id
        if item.get("read"):
            finding["read"] = item["read"]
        findings.append(finding)
    return findings


def _normalized(value: Any) -> str:
    return str(value or "").strip().lower()


def _project_reflections(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        summary = str(item.get("summary") or item.get("content") or "").strip()
        if not summary:
            continue
        finding = {
            "kind": "reflection",
            "statement": summary,
            "source_layer": "L3",
            "confidence": item.get("confidence"),
            "status": item.get("status"),
            "occurred_at": item.get("period_start_at"),
            "updated_at": item.get("updated_at") or item.get("created_at"),
            "_retrieval_score": float(item.get("confidence") or 0.5),
        }
        feedback_ref = _feedback_ref(
            "reflection",
            item,
            "reflection_id",
            "summary_id",
            "insight_id",
            "id",
        )
        if feedback_ref is not None:
            finding["feedback_ref"] = feedback_ref
        findings.append(finding)
    return findings


def _project_procedures(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        description = str(
            item.get("description") or item.get("summary") or item.get("skill_name") or ""
        ).strip()
        if not description:
            continue
        finding = {
            "kind": "procedure",
            "statement": description,
            "source_layer": "L4",
            "confidence": item.get("success_rate"),
            "status": item.get("status"),
            "occurred_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
            "_retrieval_score": float(item.get("success_rate") or 0.5),
        }
        feedback_ref = _feedback_ref(
            "procedure",
            item,
            "skill_id",
            "procedure_id",
            "experience_id",
            "id",
        )
        if feedback_ref is not None:
            finding["feedback_ref"] = feedback_ref
        findings.append(finding)
    return findings


# ---------------------------------------------------------------------------
# Inference helpers (preserved from original)
# ---------------------------------------------------------------------------


def _infer_answer_kind(*, payload: RetrievalPayload, request: RetrievalQuery) -> str:
    l2_trace = payload.trace.get("l2_query_trace")
    if isinstance(l2_trace, dict):
        semantic_frame = l2_trace.get("semantic_frame")
        if isinstance(semantic_frame, dict):
            answer_kind = str(semantic_frame.get("answer_kind") or "").strip()
            if answer_kind:
                return answer_kind

    findings_answer_kind = _infer_answer_kind_from_relationships(payload.l2_relationships)
    if findings_answer_kind is not None:
        return findings_answer_kind

    return "unknown"


def _infer_answer_kind_from_relationships(items: list[dict[str, Any]]) -> str | None:
    kind_by_entity_type = {
        "topic": "topic",
        "software": "software",
        "place": "place",
        "person": "creator",
        "group": "creator",
        "organization": "creator",
        "presence": "creator",
    }
    inferred_kinds: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        entity_type = str(item.get("object_type") or "").strip()
        if not entity_type:
            parsed = parse_entity_id(str(item.get("object_id") or "").strip())
            if parsed is None:
                continue
            entity_type = parsed[0]
        answer_kind = kind_by_entity_type.get(entity_type)
        if answer_kind:
            inferred_kinds.append(answer_kind)

    if not inferred_kinds:
        return None

    unique_kinds = list(dict.fromkeys(inferred_kinds))
    if len(unique_kinds) == 1:
        return unique_kinds[0]
    return None


def _infer_query_polarity(query: str) -> str:
    query_lower = str(query or "").strip().lower()
    if any(token in query_lower for token in ("讨厌", "不喜欢", "dislike", "hate")):
        return "negative"
    return "positive"

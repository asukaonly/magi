"""Graph-derived assertion rule evaluation."""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ....core.logger import get_logger
from ...evidence.independence import independent_evidence_key
from ..entities.catalog.lookup import get_canonical_names
from ..factual_rendering import render_behavior_observation
from ..phase1_models import L2TemporalCue
from .graph_rule_profiles import (
    _DEFAULT_USER_ENTITY_ID,
    GraphDerivedAssertionRule,
    build_graph_derived_rules_from_profiles,
    builtin_interest_rule,
)
from .occurrence_stats import summarize_occurrence_times
from .profile_worthiness import profile_evidence_reason
from .promotion import (
    AssertionPromotionInput,
    PromotionHorizon,
    evaluate_assertion_promotion,
)
from .state_machine import compute_confidence

logger = get_logger(__name__)


_LONG_HEX_VALUE_RE = re.compile(r"^[0-9a-f]{12,}$", re.IGNORECASE)


_COORDINATE_VALUE_RE = re.compile(r"^[-+]?\d{1,3}(?:\.\d+)?\s*,\s*[-+]?\d{1,3}(?:\.\d+)?$")


_URL_VALUE_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|www\.)", re.IGNORECASE)


_DOMAIN_VALUE_RE = re.compile(
    r"^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?::\d+)?/?$",
    re.IGNORECASE,
)


_EMAIL_VALUE_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


_PATH_VALUE_RE = re.compile(
    r"(?:^~?/|^\./|^\.\./|[\\/].+\.[a-z0-9]{1,8}(?:$|[?#]))",
    re.IGNORECASE,
)


_FILEISH_VALUE_RE = re.compile(
    r"^(?:img_\d+|dsc_\d+|screenshot[-_]\d+|[\w.-]+[-_][\w.-]+)"
    r"\.(?:log|tmp|cache|json|ya?ml|toml|py|pyi|ts|tsx|js|jsx|css|html?|md|txt|csv|db|sqlite|"
    r"jpg|jpeg|png|gif|webp|heic|mov|mp4|zip|gz|dmg)$",
    re.IGNORECASE,
)


@dataclass(slots=True, frozen=True)
class _EdgeCandidateContext:
    object_id: str
    object_type: str
    predicate: str
    raw_object_slug: str
    object_slug: str


@dataclass(slots=True, frozen=True)
class _EdgeEvidenceStats:
    event_ids: tuple[str, ...]
    observation_count: int
    evidence_count: int
    distinct_days: int
    first_observed_at: float
    last_observed_at: float
    span_days: float
    recency_days: float | None


async def evaluate_graph_derived_assertion_rule(
    store: Any,
    rule: GraphDerivedAssertionRule,
    *,
    l1_store: Any,
    entity_id: str = _DEFAULT_USER_ENTITY_ID,
    entity_type: str = "user",
    limit: int = 500,
    now: float | None = None,
) -> dict[str, int]:
    """Evaluate one graph-derived assertion rule and persist matching assertions."""
    edges, edges_seen = await _fetch_rule_edges(
        store=store,
        rule=rule,
        entity_id=entity_id,
        limit=limit,
    )
    object_ids = [str(edge.get("object_id") or "") for edge in edges]
    canonical_names = await get_canonical_names(store.db_path, object_ids)
    evaluation_time = float(now if now is not None else time.time())
    evidence_stats = await _load_edge_evidence_stats(
        edges=edges,
        l1_store=l1_store,
        now=evaluation_time,
        canonical_names=canonical_names,
    )
    qualifying = _qualifying_edges(
        edges=edges,
        rule=rule,
        evidence_stats=evidence_stats,
    )
    if not qualifying:
        _log_no_qualifying_edges(rule=rule, entity_id=entity_id, edges_seen=edges_seen)
        return {"edges_seen": edges_seen, "assertions_written": 0}

    assertions_written = await _write_derived_assertion_candidates(
        store=store,
        rule=rule,
        entity_id=entity_id,
        entity_type=entity_type,
        qualifying=qualifying,
        canonical_names=canonical_names,
        evidence_stats=evidence_stats,
    )
    _log_rule_completed(
        rule=rule,
        entity_id=entity_id,
        edges_seen=edges_seen,
        assertions_written=assertions_written,
    )
    return {"edges_seen": edges_seen, "assertions_written": assertions_written}


async def _fetch_rule_edges(
    *,
    store: Any,
    rule: GraphDerivedAssertionRule,
    entity_id: str,
    limit: int,
) -> tuple[list[dict[str, Any]], int]:
    edges: list[dict[str, Any]] = await store.get_relationships(
        subject_id=entity_id,
        predicates=list(rule.source_predicates),
        status="active",
        limit=limit,
    )
    edges_seen = len(edges)
    if edges_seen >= limit:
        logger.warning(
            "graph-derived assertion rule hit edge limit",
            rule_id=rule.rule_id,
            entity_id=entity_id,
            limit=limit,
        )
    return edges, edges_seen


def _qualifying_edges(
    *,
    edges: list[dict[str, Any]],
    rule: GraphDerivedAssertionRule,
    evidence_stats: dict[str, _EdgeEvidenceStats],
) -> list[dict[str, Any]]:
    return [
        edge
        for edge in edges
        if _edge_meets_rule(
            edge=edge,
            rule=rule,
            evidence_stats=evidence_stats.get(_edge_key(edge)),
        )
    ]


async def _load_edge_evidence_stats(
    *,
    edges: list[dict[str, Any]],
    l1_store: Any,
    now: float,
    canonical_names: Mapping[str, str],
) -> dict[str, _EdgeEvidenceStats]:
    event_ids = _unique_edge_event_ids(edges)
    records = await l1_store.get_evidence_records(event_ids)
    stats = {}
    for edge in edges:
        object_id = str(edge.get("object_id") or "")
        label = canonical_names.get(object_id, _object_slug(object_id))
        eligible_times = {}
        for event_id in edge.get("evidence_event_ids") or []:
            record = records.get(str(event_id))
            if record is None:
                continue
            reason = profile_evidence_reason(record, object_id=object_id, label=label)
            if reason:
                logger.debug("Profile evidence excluded", event_id=event_id, reason_code=reason)
                continue
            eligible_times[str(event_id)] = float(record["timestamp"])
        stats[_edge_key(edge)] = _evidence_stats_for_edge(edge, timestamps=eligible_times, now=now, independent_keys={identity: independent_evidence_key(records[identity]) for identity in eligible_times})
    return stats


def _unique_edge_event_ids(edges: list[dict[str, Any]]) -> list[str]:
    unique: list[str] = []
    seen: set[str] = set()
    for edge in edges:
        for raw_event_id in edge.get("evidence_event_ids") or []:
            event_id = str(raw_event_id or "").strip()
            if not event_id or event_id in seen:
                continue
            seen.add(event_id)
            unique.append(event_id)
    return unique


def _evidence_stats_for_edge(
    edge: dict[str, Any],
    *,
    timestamps: Mapping[str, float],
    now: float,
    independent_keys: Mapping[str, str],
) -> _EdgeEvidenceStats:
    timeline = summarize_occurrence_times(
        [
            (str(raw_event_id), float(timestamps[str(raw_event_id)]))
            for raw_event_id in edge.get("evidence_event_ids") or []
            if str(raw_event_id) in timestamps and float(timestamps[str(raw_event_id)]) > 0
        ],
        now=now,
    )
    if not timeline.trusted_event_ids:
        return _EdgeEvidenceStats(
            event_ids=(),
            observation_count=int(edge.get("observation_count", 0) or 0),
            evidence_count=0,
            distinct_days=0,
            first_observed_at=0.0,
            last_observed_at=0.0,
            span_days=0.0,
            recency_days=None,
        )
    assert timeline.first_observed_at is not None
    assert timeline.last_observed_at is not None
    return _EdgeEvidenceStats(
        event_ids=timeline.trusted_event_ids,
        observation_count=int(edge.get("observation_count", 0) or 0),
        evidence_count=len({independent_keys[event_id] for event_id in timeline.trusted_event_ids}),
        distinct_days=timeline.distinct_days,
        first_observed_at=timeline.first_observed_at,
        last_observed_at=timeline.last_observed_at,
        span_days=timeline.span_days,
        recency_days=timeline.recency_days,
    )


def _edge_key(edge: Mapping[str, Any]) -> str:
    triple_id = str(edge.get("triple_id") or "").strip()
    if triple_id:
        return triple_id
    return "\x1f".join(
        str(edge.get(field) or "").strip()
        for field in ("subject_id", "predicate", "object_id", "source_type")
    )


def _log_no_qualifying_edges(
    *,
    rule: GraphDerivedAssertionRule,
    entity_id: str,
    edges_seen: int,
) -> None:
    logger.debug(
        "graph-derived assertion rule had no qualifying edges",
        rule_id=rule.rule_id,
        entity_id=entity_id,
        edges_seen=edges_seen,
    )


async def _write_derived_assertion_candidates(
    *,
    store: Any,
    rule: GraphDerivedAssertionRule,
    entity_id: str,
    entity_type: str,
    qualifying: list[dict[str, Any]],
    canonical_names: dict[str, str],
    evidence_stats: dict[str, _EdgeEvidenceStats],
) -> int:
    assertions_written = 0
    for edge in qualifying:
        candidate = _candidate_from_edge(
            edge=edge,
            rule=rule,
            entity_id=entity_id,
            entity_type=entity_type,
            canonical_names=canonical_names,
            evidence_stats=evidence_stats[_edge_key(edge)],
        )
        if candidate is None:
            continue
        if not await store.upsert_derived_assertion(candidate):
            continue
        assertions_written += 1
        logger.debug(
            "graph-derived assertion rule wrote assertion",
            rule_id=rule.rule_id,
            entity_id=entity_id,
            trait_name=candidate["trait_name"],
            object_id=candidate["target_entity_id"],
            evidence_count=len(candidate["evidence_events"]),
        )
    return assertions_written


def _log_rule_completed(
    *,
    rule: GraphDerivedAssertionRule,
    entity_id: str,
    edges_seen: int,
    assertions_written: int,
) -> None:
    logger.info(
        "graph-derived assertion rule completed",
        rule_id=rule.rule_id,
        entity_id=entity_id,
        edges_seen=edges_seen,
        assertions_written=assertions_written,
    )


def _edge_meets_rule(
    *,
    edge: dict[str, Any],
    rule: GraphDerivedAssertionRule,
    evidence_stats: _EdgeEvidenceStats | None,
) -> bool:
    if int(edge.get("observation_count", 0) or 0) < rule.min_observations:
        return False
    if rule.source_types:
        source_type = str(edge.get("source_type") or "").strip().casefold()
        if source_type not in rule.source_types:
            return False
    if rule.object_types:
        object_type = str(edge.get("object_type") or "").strip().casefold()
        if object_type not in rule.object_types:
            return False
    if evidence_stats is None:
        return False
    return bool(
        evidence_stats.evidence_count >= rule.min_observations
        and evidence_stats.distinct_days >= max(1, rule.min_distinct_days)
    )


def _candidate_from_edge(
    *,
    edge: dict[str, Any],
    rule: GraphDerivedAssertionRule,
    entity_id: str,
    entity_type: str,
    canonical_names: dict[str, str],
    evidence_stats: _EdgeEvidenceStats,
) -> dict[str, Any] | None:
    context = _edge_candidate_context(edge=edge, rule=rule)
    if context is None:
        return None
    trait_value = _trait_value_for_edge(
        edge=edge,
        rule=rule,
        object_id=context.object_id,
        object_slug=context.raw_object_slug,
        canonical_names=canonical_names,
    )
    if _is_low_quality_profile_value(
        raw_slug=context.raw_object_slug,
        trait_value=trait_value,
    ):
        logger.debug(
            "graph-derived assertion rule skipped low-quality profile value",
            rule_id=rule.rule_id,
            object_id=context.object_id,
            trait_value=trait_value,
        )
        return None
    return _build_derived_assertion_candidate(
        edge=edge,
        rule=rule,
        entity_id=entity_id,
        entity_type=entity_type,
        context=context,
        trait_value=trait_value,
        evidence_stats=evidence_stats,
    )


def _edge_candidate_context(
    *,
    edge: dict[str, Any],
    rule: GraphDerivedAssertionRule,
) -> _EdgeCandidateContext | None:
    object_id = str(edge.get("object_id") or "").strip()
    object_type = str(edge.get("object_type") or "topic").strip().casefold() or "topic"
    predicate = str(edge.get("predicate") or "").strip().upper()
    raw_slug = _object_slug(object_id)
    slug = _safe_slug(raw_slug)
    if not slug:
        logger.warning(
            "graph-derived assertion rule skipped empty object slug",
            rule_id=rule.rule_id,
            object_id=object_id,
        )
        return None
    if slug != raw_slug.lower():
        slug = f"{slug}-{hashlib.sha1(object_id.encode('utf-8')).hexdigest()[:6]}"
    return _EdgeCandidateContext(
        object_id=object_id,
        object_type=object_type,
        predicate=predicate,
        raw_object_slug=raw_slug,
        object_slug=slug,
    )


def _trait_name_for_edge(
    *,
    rule: GraphDerivedAssertionRule,
    context: _EdgeCandidateContext,
) -> str:
    return rule.trait_name_template.format(
        object_id=context.object_id,
        object_type=context.object_type,
        object_slug=context.object_slug,
        raw_object_slug=context.raw_object_slug,
        predicate=context.predicate,
    )


def _confidence_for_edge(edge: dict[str, Any], *, evidence_count: int) -> float:
    """Use independent support, not repeated exposure, on the shared heuristic curve."""
    return min(float(edge.get("confidence", 0.5) or 0.5), compute_confidence(evidence_count))


def _build_derived_assertion_candidate(
    *,
    edge: dict[str, Any],
    rule: GraphDerivedAssertionRule,
    entity_id: str,
    entity_type: str,
    context: _EdgeCandidateContext,
    trait_value: str,
    evidence_stats: _EdgeEvidenceStats,
) -> dict[str, Any] | None:
    trait_name = _trait_name_for_edge(
        rule=rule,
        context=context,
    )
    source_domain = rule.source_domains[0] if rule.source_domains else "external_activity"
    promotion = evaluate_assertion_promotion(
        AssertionPromotionInput(
            trait_family=rule.trait_family,
            fact_kind="interaction_evidence",
            predicate=context.predicate,
            evidence_class=(
                "external_observation"
                if source_domain == "external_activity"
                else "unknown"
            ),
            temporal_cue=L2TemporalCue.UNSPECIFIED,
            source_strength=rule.signal_preset,
            observation_count=evidence_stats.observation_count,
            evidence_count=evidence_stats.evidence_count,
            distinct_days=evidence_stats.distinct_days,
            span_days=evidence_stats.span_days,
            recency_days=evidence_stats.recency_days,
            durable_permitted=rule.durable_permitted,
            recent_min_observations=rule.min_observations,
            recent_min_evidence=rule.min_observations,
            recent_min_distinct_days=max(1, rule.min_distinct_days),
            durable_min_observations=rule.durable_min_observations,
            durable_min_evidence=rule.durable_min_observations,
            durable_min_distinct_days=rule.durable_min_distinct_days,
            durable_min_span_days=rule.durable_min_span_days,
        )
    )
    if promotion.horizon is PromotionHorizon.EVENT_ONLY:
        return None
    expiry = promotion.expiry
    expires_at = (
        evidence_stats.last_observed_at + expiry.ttl_seconds
        if expiry.ttl_seconds is not None
        else None
    )

    return {
        "entity_id": entity_id,
        "entity_type": entity_type,
        "trait_family": rule.trait_family,
        "trait_name": trait_name,
        "trait_value": trait_value,
        "confidence_score": _confidence_for_edge(
            edge,
            evidence_count=evidence_stats.evidence_count,
        ),
        "evidence_events": list(evidence_stats.event_ids),
        "volatility_index": (
            0.7 if promotion.horizon is PromotionHorizon.RECENT else 0.2
        ),
        "source_domain": source_domain,
        "inference_depth": "topology_only",
        "validation_state": "tentative",
        "first_inferred_at": evidence_stats.first_observed_at,
        "last_validated_at": evidence_stats.last_observed_at,
        "target_entity_id": context.object_id,
        "target_entity_type": context.object_type,
        "target_scope": "entity_bound",
        "temporal_scope": expiry.temporal_scope,
        "decay_policy": expiry.decay_policy,
        "decay_anchor_at": evidence_stats.last_observed_at,
        "expires_at": expires_at,
        "memory_subdomain": (
            "state" if promotion.horizon is PromotionHorizon.RECENT else "semantic"
        ),
        "natural_summary": render_behavior_observation(trait_value, recent=promotion.horizon is PromotionHorizon.RECENT),
    }


def _trait_value_for_edge(
    *,
    edge: dict[str, Any],
    rule: GraphDerivedAssertionRule,
    object_id: str,
    object_slug: str,
    canonical_names: dict[str, str],
) -> str:
    if rule.value_strategy == "object_id":
        return object_id
    if rule.value_strategy == "object_slug":
        return object_slug
    return canonical_names.get(object_id, object_slug)


def _is_low_quality_profile_value(*, raw_slug: str, trait_value: str) -> bool:
    labels = [str(label).strip() for label in (trait_value, raw_slug) if str(label).strip()]
    if not labels:
        return True
    return all(_looks_like_profile_noise(label) for label in labels)


def _looks_like_profile_noise(label: str) -> bool:
    value = label.strip().strip("\"'`()[]{}")
    if len(value) <= 1:
        return True
    compact = value.replace(" ", "")
    if _LONG_HEX_VALUE_RE.fullmatch(compact):
        return True
    if _COORDINATE_VALUE_RE.fullmatch(compact):
        return True
    if _URL_VALUE_RE.match(value):
        return True
    if _EMAIL_VALUE_RE.fullmatch(value):
        return True
    if _DOMAIN_VALUE_RE.fullmatch(value):
        return True
    if _PATH_VALUE_RE.search(value):
        return True
    return bool(_FILEISH_VALUE_RE.fullmatch(value))


def _object_slug(object_id: str) -> str:
    if ":" in object_id:
        return object_id.split(":", 1)[1]
    return object_id


def _safe_slug(slug: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "_", slug.lower())


__all__ = [
    "GraphDerivedAssertionRule",
    "build_graph_derived_rules_from_profiles",
    "builtin_interest_rule",
    "evaluate_graph_derived_assertion_rule",
]

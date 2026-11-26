"""Recomputable occurrence statistics for assertion promotion."""

from __future__ import annotations

import json
import time
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any, TypedDict

import aiosqlite

from ....core.sqlite import sqlite_connection_async
from ..temporal_trust import (
    MAX_FUTURE_CLOCK_SKEW_SECONDS,
    trusted_event_timestamp,
)
from ..claims.route_selection import (
    LATEST_REQUESTED_ROUTES_CTES,
    REQUESTED_ROUTE_KEYS_CTE,
    REQUESTED_VALUE_CLAIMS_CTE,
)

_SUSTAINED_ENGAGEMENT_PREDICATES = frozenset(
    {
        "ATTENDED",
        "CONTRIBUTES_TO",
        "CREATES",
        "DEVELOPS",
        "MAINTAINS",
        "MEMBER_OF",
        "OWNS",
        "USES",
        "WORKS_ON",
    }
)
_FACT_KIND_CONSERVATIVE_ORDER = (
    "public_topology",
    "future_intent",
    "interaction_evidence",
    "explicit_fact",
    "stable_preference",
)
_TEMPORAL_CUE_CONSERVATIVE_ORDER = (
    "recent",
    "unspecified",
    "recurring",
    "stable",
)


def _required_text(value: Any, *, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field_name} must not be blank")
    return text


@dataclass(frozen=True, slots=True)
class ClaimRouteValueKey:
    """Stable assertion-promotion identity derived by host semantic routing."""

    target_slot_key: str
    value_fingerprint: str
    fact_valid_from: float | None = None
    fact_valid_to: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "target_slot_key",
            _required_text(self.target_slot_key, field_name="target_slot_key"),
        )
        object.__setattr__(
            self,
            "value_fingerprint",
            _required_text(self.value_fingerprint, field_name="value_fingerprint"),
        )


@dataclass(frozen=True, slots=True)
class OccurrenceTimelineStats:
    """Trusted-time portion of occurrence statistics.

    Event identity counts are intentionally owned by the caller. This value only
    summarizes event times that the caller has already classified as suitable
    for calendar arithmetic.
    """

    trusted_event_ids: tuple[str, ...]
    distinct_days: int
    first_observed_at: float | None
    last_observed_at: float | None
    span_days: float
    recency_days: float | None


class AssertionPromotionFields(TypedDict):
    """Typed subset forwarded to the assertion promotion evaluator."""

    fact_kind: str
    predicate: str
    temporal_cue: str
    evidence_class: str
    source_strength: str
    durable_permitted: bool
    observation_count: int
    evidence_count: int
    distinct_days: int
    span_days: float
    recency_days: float | None


class _AggregatedPromotionPolicy(TypedDict):
    """Deterministic policy fields aggregated from supporting claims."""

    fact_kind: str
    canonical_predicate: str
    temporal_cue: str
    recent_policy_event_ids: tuple[str, ...]
    evidence_class: str
    source_strength: str
    durable_permitted: bool


@dataclass(frozen=True, slots=True)
class ClaimOccurrenceStats:
    """Full-ledger promotion statistics for one routed slot and typed value."""

    key: ClaimRouteValueKey
    fact_kind: str
    canonical_predicate: str
    temporal_cue: str
    evidence_class: str
    source_strength: str
    durable_permitted: bool
    claim_ids: tuple[str, ...]
    supporting_event_ids: tuple[str, ...]
    trusted_event_ids: tuple[str, ...]
    recent_policy_event_ids: tuple[str, ...]
    observation_count: int
    evidence_count: int
    distinct_days: int
    first_observed_at: float | None
    last_observed_at: float | None
    span_days: float
    recency_days: float | None

    def promotion_fields(self) -> AssertionPromotionFields:
        """Return all ledger-owned fields consumed by AssertionPromotionInput."""

        return {
            "fact_kind": self.fact_kind,
            "predicate": self.canonical_predicate,
            "temporal_cue": self.temporal_cue,
            "evidence_class": self.evidence_class,
            "source_strength": self.source_strength,
            "durable_permitted": self.durable_permitted,
            "observation_count": self.observation_count,
            "evidence_count": self.evidence_count,
            "distinct_days": self.distinct_days,
            "span_days": self.span_days,
            "recency_days": self.recency_days,
        }


@dataclass(frozen=True, slots=True)
class _ClaimPolicyEvidence:
    claim_id: str
    event_id: str
    fact_kind: str
    canonical_predicate: str
    temporal_cue: str
    evidence_class: str


def _aggregate_promotion_policy(
    rows: Iterable[_ClaimPolicyEvidence],
) -> _AggregatedPromotionPolicy:
    """Aggregate promotion semantics by deterministic source-authority tiers."""

    material = tuple(rows)
    if not material:
        raise ValueError("promotion policy requires supporting Claim evidence")
    all_claim_ids = {row.claim_id for row in material}
    direct_claim_ids = {
        row.claim_id for row in material if row.evidence_class == "user_self_report"
    }
    sustained_claim_ids = {
        row.claim_id
        for row in material
        if row.canonical_predicate in _SUSTAINED_ENGAGEMENT_PREDICATES
    }
    external_claim_ids = {
        row.claim_id for row in material if row.evidence_class == "external_observation"
    }
    if direct_claim_ids:
        source_strength = "direct_user"
        policy_claim_ids = direct_claim_ids
    elif sustained_claim_ids:
        source_strength = "sustained_engagement"
        policy_claim_ids = sustained_claim_ids
    elif external_claim_ids:
        source_strength = "passive_exposure"
        policy_claim_ids = external_claim_ids
    else:
        source_strength = "structured_source"
        policy_claim_ids = all_claim_ids

    selected = tuple(row for row in material if row.claim_id in policy_claim_ids)
    fact_kinds = {row.fact_kind for row in selected}
    predicates = {row.canonical_predicate for row in selected if row.canonical_predicate}
    temporal_cues = {row.temporal_cue for row in selected}
    evidence_classes = {row.evidence_class for row in selected if row.evidence_class}
    temporal_cue = _aggregate_temporal_cue(temporal_cues)
    return {
        "fact_kind": _conservative_value(
            fact_kinds,
            order=_FACT_KIND_CONSERVATIVE_ORDER,
            fallback="explicit_fact",
        ),
        "canonical_predicate": _aggregate_predicate(
            predicates,
            source_strength=source_strength,
        ),
        "temporal_cue": temporal_cue,
        "recent_policy_event_ids": _recent_policy_event_ids(
            selected,
            temporal_cue=temporal_cue,
        ),
        "evidence_class": _aggregate_evidence_class(
            evidence_classes,
            source_strength=source_strength,
        ),
        "source_strength": source_strength,
        "durable_permitted": source_strength == "direct_user",
    }


def _recent_policy_event_ids(
    rows: Iterable[_ClaimPolicyEvidence],
    *,
    temporal_cue: str,
) -> tuple[str, ...]:
    """Return evidence whose wording makes the selected policy recent."""

    if temporal_cue != "recent":
        return ()
    material = tuple(rows)
    cues = {row.temporal_cue for row in material}
    if "one_off" in cues and len(cues) > 1:
        relevant = material
    else:
        relevant = tuple(row for row in material if row.temporal_cue == "recent")
    return tuple(sorted({row.event_id for row in relevant if row.event_id}))


def _conservative_value(
    values: set[str],
    *,
    order: tuple[str, ...],
    fallback: str,
) -> str:
    normalized = {str(value or "").strip().casefold() for value in values}
    normalized.discard("")
    if len(normalized) == 1:
        return next(iter(normalized))
    for candidate in order:
        if candidate in normalized:
            return candidate
    return fallback


def _aggregate_predicate(values: set[str], *, source_strength: str) -> str:
    normalized = {str(value or "").strip().upper() for value in values}
    normalized.discard("")
    if len(normalized) == 1:
        return next(iter(normalized))
    if source_strength == "sustained_engagement":
        sustained = sorted(normalized & _SUSTAINED_ENGAGEMENT_PREDICATES)
        if sustained:
            return sustained[0]
    return ""


def _aggregate_temporal_cue(values: set[str]) -> str:
    normalized = {str(value or "").strip().casefold() for value in values}
    normalized.discard("")
    if len(normalized) == 1:
        return next(iter(normalized))
    if "one_off" in normalized:
        return "recent"
    for candidate in _TEMPORAL_CUE_CONSERVATIVE_ORDER:
        if candidate in normalized:
            return candidate
    return "unspecified"


def _aggregate_evidence_class(values: set[str], *, source_strength: str) -> str:
    if source_strength == "direct_user":
        return "user_self_report"
    if source_strength == "passive_exposure":
        return "external_observation"
    normalized = {str(value or "").strip().casefold() for value in values}
    normalized.discard("")
    return next(iter(normalized)) if len(normalized) == 1 else "mixed"


def _normalized_evidence_class(
    value: object,
    *,
    source_domain: object,
    author_type: object,
) -> str:
    explicit = str(value or "").strip().casefold()
    if explicit:
        return explicit
    domain = str(source_domain or "").strip().casefold()
    author = str(author_type or "").strip().casefold()
    if domain == "user_authored" and author in {"", "user"}:
        return "user_self_report"
    if domain == "external_activity":
        return "external_observation"
    if domain == "runtime_telemetry":
        return "system_runtime"
    return "unknown"


def summarize_occurrence_times(
    event_times: Iterable[tuple[str, float]],
    *,
    now: float,
    local_timezone: tzinfo | None = None,
) -> OccurrenceTimelineStats:
    """Summarize distinct exact event times using the user's local calendar days.

    A conflicting timestamp for the same event is excluded instead of selecting
    an arbitrary value and inventing date, span, or recency evidence.
    """

    times_by_event: dict[str, set[float]] = defaultdict(set)
    resolved_now = float(now)
    for raw_event_id, raw_timestamp in event_times:
        event_id = str(raw_event_id or "").strip()
        timestamp = trusted_event_timestamp(raw_timestamp, now=resolved_now)
        if event_id and timestamp is not None:
            times_by_event[event_id].add(timestamp)
    trusted_times = sorted(
        (
            (event_id, next(iter(timestamps)))
            for event_id, timestamps in times_by_event.items()
            if len(timestamps) == 1
        ),
        key=lambda item: (item[1], item[0]),
    )
    if not trusted_times:
        return OccurrenceTimelineStats(
            trusted_event_ids=(),
            distinct_days=0,
            first_observed_at=None,
            last_observed_at=None,
            span_days=0.0,
            recency_days=None,
        )

    def calendar_day(timestamp: float):  # type: ignore[no-untyped-def]
        if local_timezone is None:
            return datetime.fromtimestamp(timestamp).date()
        return datetime.fromtimestamp(timestamp, tz=local_timezone).date()

    timestamps = [timestamp for _event_id, timestamp in trusted_times]
    first_observed_at = timestamps[0]
    last_observed_at = timestamps[-1]
    return OccurrenceTimelineStats(
        trusted_event_ids=tuple(event_id for event_id, _timestamp in trusted_times),
        distinct_days=len({calendar_day(timestamp) for timestamp in timestamps}),
        first_observed_at=first_observed_at,
        last_observed_at=last_observed_at,
        span_days=max(0.0, (last_observed_at - first_observed_at) / 86_400),
        recency_days=max(0.0, (resolved_now - last_observed_at) / 86_400),
    )


async def materialized_assertion_stats(
    db: aiosqlite.Connection,
    assertion_ids: Iterable[str],
) -> dict[str, ClaimOccurrenceStats]:
    """Load current Claim support for assertions with a single materialized route."""
    async with db.execute(
        f"""
        WITH requested_assertions(id) AS (SELECT value FROM json_each(?)),
        requested_claims AS (
            SELECT DISTINCT claim_id
            FROM l2_claim_projection_outcomes INDEXED BY idx_l2_projected_assertion_target
            WHERE target_id IN (SELECT id FROM requested_assertions)
              AND target_kind = 'assertion' AND outcome = 'projected' AND invalidated_at IS NULL
        ), {LATEST_REQUESTED_ROUTES_CTES}
        SELECT DISTINCT receipts.target_id, route.target_slot_key, route.value_fingerprint,
               claim.fact_valid_from, claim.fact_valid_to
        FROM latest_routes AS route
        CROSS JOIN l2_claim_projection_outcomes AS receipts INDEXED BY idx_l2_claim_outcomes_latest
          ON receipts.claim_id = route.claim_id AND receipts.attempt_key = route.attempt_key
         AND receipts.route_contract_version = route.route_contract_version
        JOIN l2_grounded_claims AS claim ON claim.claim_id = route.claim_id
        JOIN tom_trait_assertions AS assertion ON assertion.assertion_id = receipts.target_id
         AND assertion.slot_key = route.target_slot_key
        WHERE route.route_rank = 1 AND route.outcome = 'routed' AND route.value_fingerprint IS NOT NULL
          AND claim.availability = 'active' AND receipts.target_kind = 'assertion'
          AND receipts.outcome = 'projected' AND receipts.invalidated_at IS NULL
          AND receipts.target_id IN (SELECT id FROM requested_assertions)
        """,
        (json.dumps(list(assertion_ids)),),
    ) as cursor:
        keys_by_assertion: dict[str, set[ClaimRouteValueKey]] = defaultdict(set)
        for assertion_id, slot, value, start, end in await cursor.fetchall():
            keys_by_assertion[assertion_id].add(ClaimRouteValueKey(slot, value, start, end))
    stats = await load_routed_claim_occurrence_stats_on_connection(
        db, keys=(key for keys in keys_by_assertion.values() for key in keys)
    )
    result: dict[str, ClaimOccurrenceStats] = {}
    for assertion_id, keys in keys_by_assertion.items():
        if len(keys) == 1:
            support = stats.get(next(iter(keys)))
            if support is not None:
                result[assertion_id] = support
    return result


async def load_routed_claim_occurrence_stats(
    db_path: str,
    *,
    keys: Iterable[ClaimRouteValueKey],
    now: float | None = None,
    local_timezone: tzinfo | None = None,
) -> dict[ClaimRouteValueKey, ClaimOccurrenceStats]:
    """Open the ledger and recompute promotion statistics for routed values."""

    async with sqlite_connection_async(db_path) as db:
        db.row_factory = aiosqlite.Row
        return await load_routed_claim_occurrence_stats_on_connection(
            db,
            keys=keys,
            now=now,
            local_timezone=local_timezone,
        )


async def load_routed_claim_occurrence_stats_on_connection(
    db: aiosqlite.Connection,
    *,
    keys: Iterable[ClaimRouteValueKey],
    now: float | None = None,
    local_timezone: tzinfo | None = None,
) -> dict[ClaimRouteValueKey, ClaimOccurrenceStats]:
    """Recompute promotion counts from active Claims and their latest valid route.

    Occurrence and evidence counts include all distinct grounded Claims and
    supporting events. Calendar-day, span, and recency statistics include only
    supporting evidence with ``exact`` or ``calendar_anchor`` quality. A
    document date is precise enough for day arithmetic even when it does not
    identify an exact instant; file order and file mtime are not.
    """

    normalized_keys = tuple(
        sorted(
            set(keys),
            key=lambda key: (key.target_slot_key, key.value_fingerprint),
        )
    )
    if not normalized_keys:
        return {}
    query_keys_json = json.dumps(
        [
            {
                "target_slot_key": key.target_slot_key,
                "value_fingerprint": key.value_fingerprint,
                "fact_valid_from": key.fact_valid_from,
                "fact_valid_to": key.fact_valid_to,
            }
            for key in normalized_keys
        ],
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    db.row_factory = aiosqlite.Row
    async with db.execute(
        f"""
        WITH {REQUESTED_ROUTE_KEYS_CTE},
        {REQUESTED_VALUE_CLAIMS_CTE},
        {LATEST_REQUESTED_ROUTES_CTES}
        SELECT
            latest.target_slot_key,
            latest.value_fingerprint,
            claims.claim_id,
            claims.fact_valid_from,
            claims.fact_valid_to,
            claims.fact_kind,
            claims.canonical_predicate,
            claims.temporal_cue,
            evidence.event_id,
            evidence.event_time,
            evidence.timestamp_quality,
            evidence.evidence_class,
            evidence.source_domain,
            evidence.author_type,
            evidence.evidence_locator_json
        FROM latest_routes AS latest
        JOIN requested_keys AS requested
          ON requested.target_slot_key = latest.target_slot_key
         AND requested.value_fingerprint = latest.value_fingerprint
        JOIN l2_grounded_claims AS claims
          ON claims.claim_id = latest.claim_id
         AND claims.availability = 'active'
         AND claims.fact_valid_from IS requested.fact_valid_from
         AND claims.fact_valid_to IS requested.fact_valid_to
        JOIN l2_claim_evidence AS evidence
          ON evidence.claim_id = claims.claim_id
         AND evidence.link_role = 'supporting'
        WHERE latest.route_rank = 1
          AND latest.outcome = 'routed'
          AND NOT EXISTS (
                SELECT 1
                FROM l2_claim_evidence AS governed_evidence
                JOIN memory_source_event_tombstones AS tombstones
                  ON tombstones.event_id = governed_evidence.event_id
                WHERE governed_evidence.claim_id = claims.claim_id
          )
        ORDER BY latest.target_slot_key, latest.value_fingerprint,
                 claims.claim_id, evidence.event_id
        """,
        (query_keys_json,),
    ) as cursor:
        rows = await cursor.fetchall()

    resolved_now = float(time.time() if now is None else now)
    independent_by_key: dict[ClaimRouteValueKey, set[str]] = defaultdict(set)
    claims_by_key: dict[ClaimRouteValueKey, set[str]] = defaultdict(set)
    evidence_by_key: dict[ClaimRouteValueKey, set[str]] = defaultdict(set)
    exact_times_by_key: dict[ClaimRouteValueKey, list[tuple[str, float]]] = defaultdict(list)
    policy_evidence_by_key: dict[ClaimRouteValueKey, list[_ClaimPolicyEvidence]] = defaultdict(list)
    for row in rows:
        key = ClaimRouteValueKey(
            target_slot_key=str(row["target_slot_key"]),
            value_fingerprint=str(row["value_fingerprint"]),
            fact_valid_from=row["fact_valid_from"],
            fact_valid_to=row["fact_valid_to"],
        )
        claim_id = str(row["claim_id"])
        event_id = str(row["event_id"])
        claims_by_key[key].add(claim_id)
        evidence_by_key[key].add(event_id)
        locator = json.loads(row["evidence_locator_json"] or "{}")
        independent_by_key[key].add(str(locator.get("independent_evidence_key") or event_id))
        policy_evidence_by_key[key].append(
            _ClaimPolicyEvidence(
                claim_id=claim_id,
                event_id=event_id,
                fact_kind=str(row["fact_kind"] or "").strip().casefold(),
                canonical_predicate=str(row["canonical_predicate"] or "").strip().upper(),
                temporal_cue=str(row["temporal_cue"] or "").strip().casefold(),
                evidence_class=_normalized_evidence_class(
                    row["evidence_class"],
                    source_domain=row["source_domain"],
                    author_type=row["author_type"],
                ),
            )
        )
        if str(row["timestamp_quality"] or "").strip().casefold() not in {
            "exact",
            "calendar_anchor",
        }:
            continue
        event_time = row["event_time"]
        if event_time is None:
            continue
        try:
            exact_times_by_key[key].append((event_id, float(event_time)))
        except (TypeError, ValueError):
            continue

    result: dict[ClaimRouteValueKey, ClaimOccurrenceStats] = {}
    for key in normalized_keys:
        claim_ids = claims_by_key.get(key)
        if not claim_ids:
            continue
        supporting_event_ids = evidence_by_key[key]
        timeline = summarize_occurrence_times(
            exact_times_by_key.get(key, ()),
            now=resolved_now,
            local_timezone=local_timezone,
        )
        promotion_policy = _aggregate_promotion_policy(policy_evidence_by_key[key])
        result[key] = ClaimOccurrenceStats(
            key=key,
            fact_kind=str(promotion_policy["fact_kind"]),
            canonical_predicate=str(promotion_policy["canonical_predicate"]),
            temporal_cue=str(promotion_policy["temporal_cue"]),
            evidence_class=str(promotion_policy["evidence_class"]),
            source_strength=str(promotion_policy["source_strength"]),
            durable_permitted=bool(promotion_policy["durable_permitted"]),
            claim_ids=tuple(sorted(claim_ids)),
            supporting_event_ids=tuple(sorted(supporting_event_ids)),
            trusted_event_ids=timeline.trusted_event_ids,
            recent_policy_event_ids=tuple(promotion_policy["recent_policy_event_ids"]),
            observation_count=len(claim_ids),
            evidence_count=len(independent_by_key[key]),
            distinct_days=timeline.distinct_days,
            first_observed_at=timeline.first_observed_at,
            last_observed_at=timeline.last_observed_at,
            span_days=timeline.span_days,
            recency_days=timeline.recency_days,
        )
    return result


__all__ = [
    "ClaimOccurrenceStats",
    "ClaimRouteValueKey",
    "MAX_FUTURE_CLOCK_SKEW_SECONDS",
    "OccurrenceTimelineStats",
    "load_routed_claim_occurrence_stats",
    "load_routed_claim_occurrence_stats_on_connection",
    "summarize_occurrence_times",
]

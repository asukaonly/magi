"""Historical reconstruction for governed L2 relationships."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Dict, List, Literal, overload

import aiosqlite

from ....core.sqlite import sqlite_connection_async
from ..corrections.fingerprints import scope_matches
from ..corrections.forget_governance import forget_rules_for_claims
from ..corrections.models import CorrectionTargetKind
from ..storage.database import CognitionDatabase
from .common import (
    select_governed_range_rows,
)
from .relationship_history_sql import (
    _build_batch_historical_candidate_query,
    _relationship_matches_requested_filters,
    _select_historical_candidate_triple_ids,
)
from .relationship_version_history import (
    _current_relationship_snapshot,
    _materialize_relationship_states,
    _relationship_overlaps_request,
    _relationship_scope_priority,
    _relationship_version_to_dict,
)


async def _list_governed_relationship_history(
    database: CognitionDatabase,
    *,
    subject_id: str | None,
    entity_ids: List[str] | None,
    direction: str,
    object_id: str | None,
    predicates: List[str] | None,
    object_types: List[str] | None,
    evidence_classes: List[str] | None,
    triple_ids: List[str] | None,
    requested_scope: Mapping[str, Any],
    effective_at: float,
    effective_range: tuple[float | None, float | None] | None,
    limit: int,
) -> List[Dict[str, Any]]:
    candidate_triple_ids = await _select_historical_candidate_triple_ids(
        database,
        subject_id=subject_id,
        entity_ids=entity_ids,
        direction=direction,
        object_id=object_id,
        predicates=predicates,
        object_types=object_types,
        evidence_classes=evidence_classes,
        triple_ids=triple_ids,
        requested_scope=requested_scope,
        effective_at=effective_at,
        effective_range=effective_range,
        limit=limit,
    )
    if not candidate_triple_ids:
        return []

    candidate_placeholders = ", ".join("?" for _ in candidate_triple_ids)
    version_sql = """
        SELECT v.*
        FROM knowledge_graph_versions v
        WHERE v.governance_complete = 1
          AND v.triple_id IN ({candidate_placeholders})
    """
    version_sql = version_sql.format(candidate_placeholders=candidate_placeholders)
    version_args = list(candidate_triple_ids)
    current_sql = (
        "SELECT g.* FROM knowledge_graph g " f"WHERE g.triple_id IN ({candidate_placeholders})"
    )
    current_args = list(candidate_triple_ids)

    async with sqlite_connection_async(database.db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            version_sql + " ORDER BY v.triple_id, v.created_at, v.version_id",
            tuple(version_args),
        ) as cursor:
            version_rows = await cursor.fetchall()
        async with db.execute(current_sql, tuple(current_args)) as cursor:
            current_rows = await cursor.fetchall()

    snapshots = [_relationship_version_to_dict(dict(row)) for row in version_rows]
    snapshots.extend(_current_relationship_snapshot(row) for row in current_rows)
    relationships = _materialize_relationship_states(snapshots)
    relationships = await _apply_relationship_forget_rules(database, relationships)
    relationships = [
        relationship
        for relationship in relationships
        if _relationship_matches_requested_filters(
            relationship,
            subject_id=subject_id,
            entity_ids=entity_ids,
            direction=direction,
            object_id=object_id,
            predicates=predicates,
            object_types=object_types,
            evidence_classes=evidence_classes,
            triple_ids=triple_ids,
        )
        and scope_matches(relationship.get("scope"), requested_scope)
        and _relationship_overlaps_request(
            relationship,
            effective_at=effective_at,
            effective_range=effective_range,
        )
    ]
    relationships.sort(key=_relationship_scope_priority, reverse=True)

    if effective_range is not None:
        return select_governed_range_rows(
            relationships,
            identity_field="_governed_version_id",
            range_start=effective_range[0],
            range_end=effective_range[1],
            limit=limit,
        )

    current_by_slot: dict[str, Dict[str, Any]] = {}
    for relationship in relationships:
        slot = str(relationship.get("slot_key") or relationship.get("triple_id") or "")
        current_by_slot.setdefault(slot, relationship)
        if len(current_by_slot) >= limit:
            break
    return list(current_by_slot.values())


async def _batch_list_governed_relationship_history(
    database: CognitionDatabase,
    *,
    entity_ids: List[str],
    direction: str,
    object_id: str | None,
    predicates: List[str] | None,
    object_types: List[str] | None,
    evidence_classes: List[str] | None,
    requested_scope: Mapping[str, Any],
    effective_at: float,
    effective_range: tuple[float | None, float | None] | None,
    limit_per_entity: int,
) -> Dict[str, List[Dict[str, Any]]]:
    """Reconstruct governed history for many entities with fixed query count."""
    unique_ids = list(dict.fromkeys(str(item) for item in entity_ids if item))
    if not unique_ids:
        return {}
    candidate_sql, candidate_args = _build_batch_historical_candidate_query(
        entity_ids=unique_ids,
        direction=direction,
        object_id=object_id,
        predicates=predicates,
        object_types=object_types,
        evidence_classes=evidence_classes,
        requested_scope=requested_scope,
        effective_at=effective_at,
        effective_range=effective_range,
        limit_per_entity=limit_per_entity,
    )
    async with sqlite_connection_async(database.db_path) as db:
        async with db.execute(candidate_sql, tuple(candidate_args)) as cursor:
            candidate_rows = await cursor.fetchall()
    candidates_by_entity: dict[str, set[str]] = {entity_id: set() for entity_id in unique_ids}
    for entity_id, triple_id in candidate_rows:
        candidates_by_entity[str(entity_id)].add(str(triple_id))
    candidate_triple_ids = list(
        dict.fromkeys(
            triple_id for entity_id in unique_ids for triple_id in candidates_by_entity[entity_id]
        )
    )
    if not candidate_triple_ids:
        return {entity_id: [] for entity_id in unique_ids}

    candidate_placeholders = ", ".join("?" for _ in candidate_triple_ids)
    async with sqlite_connection_async(database.db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            f"""
            SELECT v.*
            FROM knowledge_graph_versions AS v
            WHERE v.governance_complete = 1
              AND v.triple_id IN ({candidate_placeholders})
            ORDER BY v.triple_id, v.created_at, v.version_id
            """,
            tuple(candidate_triple_ids),
        ) as cursor:
            version_rows = await cursor.fetchall()
        async with db.execute(
            f"SELECT g.* FROM knowledge_graph AS g "
            f"WHERE g.triple_id IN ({candidate_placeholders})",
            tuple(candidate_triple_ids),
        ) as cursor:
            current_rows = await cursor.fetchall()

    snapshots = [_relationship_version_to_dict(dict(row)) for row in version_rows]
    snapshots.extend(_current_relationship_snapshot(row) for row in current_rows)
    materialized = _materialize_relationship_states(snapshots)
    materialized = await _apply_relationship_forget_rules(database, materialized)
    result: Dict[str, List[Dict[str, Any]]] = {}
    requested_limit = max(1, int(limit_per_entity))
    for entity_id in unique_ids:
        candidate_ids = candidates_by_entity[entity_id]
        relationships = [
            relationship
            for relationship in materialized
            if str(relationship.get("triple_id") or "") in candidate_ids
            and _relationship_matches_requested_filters(
                relationship,
                subject_id=None,
                entity_ids=[entity_id],
                direction=direction,
                object_id=object_id,
                predicates=predicates,
                object_types=object_types,
                evidence_classes=evidence_classes,
                triple_ids=None,
            )
            and scope_matches(relationship.get("scope"), requested_scope)
            and _relationship_overlaps_request(
                relationship,
                effective_at=effective_at,
                effective_range=effective_range,
            )
        ]
        relationships.sort(key=_relationship_scope_priority, reverse=True)
        if effective_range is not None:
            result[entity_id] = select_governed_range_rows(
                relationships,
                identity_field="_governed_version_id",
                range_start=effective_range[0],
                range_end=effective_range[1],
                limit=requested_limit,
            )
            continue
        current_by_slot: dict[str, Dict[str, Any]] = {}
        for relationship in relationships:
            slot = str(relationship.get("slot_key") or relationship.get("triple_id") or "")
            current_by_slot.setdefault(slot, relationship)
            if len(current_by_slot) >= requested_limit:
                break
        result[entity_id] = list(current_by_slot.values())
    return result


async def _apply_relationship_forget_rules(
    database: CognitionDatabase,
    relationships: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if not relationships:
        return relationships
    async with sqlite_connection_async(database.db_path) as db:
        rules_by_claim = await forget_rules_for_claims(
            db,
            target_kind=CorrectionTargetKind.EDGE,
            claim_fingerprints=(
                str(relationship.get("claim_fingerprint") or "") for relationship in relationships
            ),
        )
    governed: List[Dict[str, Any]] = []
    for relationship in relationships:
        fingerprint = str(relationship.get("claim_fingerprint") or "")
        segments = [relationship]
        for rule in rules_by_claim.get(fingerprint, ()):
            forget_kind = str(rule["forget_kind"])
            if forget_kind == "entity":
                segments = []
                break
            forgotten_event_ids = {
                str(event_id) for event_id in rule.get("forgotten_event_ids", ())
            }
            if forget_kind == "event":
                segments = [
                    filtered
                    for segment in segments
                    if (
                        filtered := _without_forgotten_relationship_evidence(
                            segment,
                            forgotten_event_ids=forgotten_event_ids,
                        )
                    )
                    is not None
                ]
                if not segments:
                    break
                continue
            effective_from = rule.get("effective_from")
            effective_to = rule.get("effective_to")
            if effective_from is None or effective_to is None:
                segments = []
                break
            filtered_segments: List[Dict[str, Any]] = []
            for segment in segments:
                segment_evidence = {
                    str(event_id) for event_id in segment.get("evidence_event_ids", ())
                }
                if not _relationship_overlaps_forget_interval(
                    segment,
                    forget_from=float(effective_from),
                    forget_to=float(effective_to),
                ):
                    if segment_evidence.intersection(forgotten_event_ids):
                        filtered_segments.append(
                            _without_forgotten_relationship_evidence(
                                segment,
                                forgotten_event_ids=forgotten_event_ids,
                                preserve_empty=True,
                            )
                        )
                    else:
                        filtered_segments.append(segment)
                    continue
                if segment_evidence.intersection(forgotten_event_ids):
                    filtered = _without_forgotten_relationship_evidence(
                        segment,
                        forgotten_event_ids=forgotten_event_ids,
                    )
                    if filtered is not None:
                        filtered_segments.append(filtered)
                    continue
                filtered_segments.extend(
                    _subtract_forgotten_relationship_interval(
                        segment,
                        forget_from=float(effective_from),
                        forget_to=float(effective_to),
                        rule_id=str(rule["rule_id"]),
                    )
                )
            segments = filtered_segments
            if not segments:
                break
        governed.extend(segments)
    return governed


@overload
def _without_forgotten_relationship_evidence(
    relationship: Dict[str, Any],
    *,
    forgotten_event_ids: set[str],
    preserve_empty: Literal[True],
) -> Dict[str, Any]: ...


@overload
def _without_forgotten_relationship_evidence(
    relationship: Dict[str, Any],
    *,
    forgotten_event_ids: set[str],
    preserve_empty: Literal[False] = False,
) -> Dict[str, Any] | None: ...


def _without_forgotten_relationship_evidence(
    relationship: Dict[str, Any],
    *,
    forgotten_event_ids: set[str],
    preserve_empty: bool = False,
) -> Dict[str, Any] | None:
    if not forgotten_event_ids:
        return relationship
    original = [str(event_id) for event_id in relationship.get("evidence_event_ids", ())]
    retained = [str(event_id) for event_id in original if str(event_id) not in forgotten_event_ids]
    if len(retained) == len(original):
        return relationship
    if original and not retained and not preserve_empty:
        return None
    filtered = dict(relationship)
    filtered["evidence_event_ids"] = retained
    filtered["observation_count"] = len(retained)
    filtered["evidence_text"] = ""
    filtered["natural_summary"] = ""
    return filtered


def _relationship_overlaps_forget_interval(
    relationship: Mapping[str, Any],
    *,
    forget_from: float,
    forget_to: float,
) -> bool:
    start_raw = relationship.get("valid_from")
    end_raw = relationship.get("valid_to")
    start = float(start_raw) if start_raw is not None else -math.inf
    end = float(end_raw) if end_raw is not None else math.inf
    return max(start, forget_from) <= min(end, forget_to)


def _subtract_forgotten_relationship_interval(
    relationship: Dict[str, Any],
    *,
    forget_from: float,
    forget_to: float,
    rule_id: str,
) -> List[Dict[str, Any]]:
    start_raw = relationship.get("valid_from")
    end_raw = relationship.get("valid_to")
    start = float(start_raw) if start_raw is not None else -math.inf
    end = float(end_raw) if end_raw is not None else math.inf
    removed_end = math.nextafter(forget_to, math.inf)
    overlap_start = max(start, forget_from)
    overlap_end = min(end, removed_end)
    if overlap_start >= overlap_end:
        return [relationship]

    fragments: List[Dict[str, Any]] = []
    if start < overlap_start:
        left = dict(relationship)
        left["valid_to"] = overlap_start
        left["evidence_text"] = ""
        left["natural_summary"] = ""
        left["_governed_version_id"] = (
            f"{relationship.get('_governed_version_id')}:{rule_id}:before"
        )
        fragments.append(left)
    if overlap_end < end:
        right = dict(relationship)
        right["valid_from"] = overlap_end
        right["evidence_text"] = ""
        right["natural_summary"] = ""
        right["_governed_version_id"] = (
            f"{relationship.get('_governed_version_id')}:{rule_id}:after"
        )
        fragments.append(right)
    return fragments


__all__ = ["_list_governed_relationship_history"]

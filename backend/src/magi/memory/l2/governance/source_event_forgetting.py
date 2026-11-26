"""User-driven forgetting of canonical source events and their L2 evidence."""

from __future__ import annotations

import json
import time
from collections.abc import Iterable, Mapping
from typing import Any, Protocol, cast

import aiosqlite

from ....core.logger import get_logger
from ....core.sqlite import sqlite_connection_async
from ...embedding.ports import VectorIndex
from ...source_event_governance import (
    normalize_source_event_ids,
    source_event_tombstone_ids,
    tombstone_source_event_ids,
)
from ..assertions.promotion_forgetting import (
    assertion_route_keys_for_source_events,
    reconcile_assertion_promotion_after_forget,
)
from ..assertions.source_event_claims import assertion_claims_for_events
from ..assertions.source_event_forgetting import remove_assertion_evidence
from ..claims.repository import redact_grounded_claims_for_source_events
from ..corrections.cache_signals import mark_subject_changed
from ..corrections.forget_governance import ForgottenClaim
from ..corrections.forget_lineage import (
    apply_correction_forget_barriers,
    revert_corrections_for_forgotten_source_events,
)
from ..corrections.models import CorrectionTargetKind
from ..corrections.repository import MemoryCorrectionRepository
from ..entities.source_event_forgetting import forget_entity_evidence
from ..experiences.source_event_forgetting import forget_experience_evidence
from ..graph.edge_vector_cleanup import clean_invalidated_edge_vectors, stage_edge_vector_cleanup
from ..graph.source_event_claims import relationship_claims_for_events
from ..graph.source_event_forgetting import remove_relationship_evidence
from .derivation_refresh import (
    invalidate_forgotten_derivations,
    rebuild_forgotten_subject_views,
)

logger = get_logger(__name__)


class _SourceEventForgettingHostProtocol(Protocol):
    db_path: str
    _edge_vector_index: VectorIndex | None

    async def initialize(self) -> None: ...

    async def resolve_independent_evidence_keys(self, event_ids: list[str]) -> dict[str, str]: ...

    def memory_correction_job_guard(self) -> Any: ...

    async def _stage_source_event_link_forget_on_connection(
        self,
        db: aiosqlite.Connection,
        *,
        event_ids: tuple[str, ...],
        reason: str,
    ) -> int: ...


class L2StoreSourceEventForgettingMixin:
    """Remove L2 support from user-deleted source events."""

    async def is_source_event_tombstoned(self, event_id: str) -> bool:
        """Return whether an event has completed durable delete governance."""
        host = cast(_SourceEventForgettingHostProtocol, self)
        await host.initialize()
        normalized = normalize_source_event_ids([event_id])
        if not normalized:
            return False
        async with sqlite_connection_async(host.db_path) as db:
            return bool(await source_event_tombstone_ids(db, normalized))

    async def tombstone_source_events(
        self,
        event_ids: Iterable[str],
        *,
        reason: str,
    ) -> int:
        """Block source events and reconcile Claim-backed assertions atomically."""
        host = cast(_SourceEventForgettingHostProtocol, self)
        await host.initialize()
        normalized = normalize_source_event_ids(event_ids)
        if not normalized:
            return 0
        affected_subjects: dict[str, int] = {}
        async with host.memory_correction_job_guard():
            async with sqlite_connection_async(host.db_path) as db:
                db.row_factory = aiosqlite.Row
                await db.execute("BEGIN IMMEDIATE")
                try:
                    now = time.time()
                    inserted = int(
                        await tombstone_source_event_ids(
                            db,
                            event_ids=normalized,
                            reason=reason,
                            created_at=now,
                        )
                    )
                    await _complete_forgotten_projection_jobs(
                        db,
                        event_ids=normalized,
                        now=now,
                    )
                    assertion_route_keys = await assertion_route_keys_for_source_events(
                        db,
                        event_ids=normalized,
                    )
                    await redact_grounded_claims_for_source_events(
                        db,
                        event_ids=normalized,
                        reason=reason,
                        now=now,
                    )
                    routed: dict[str, ForgottenClaim] = {}
                    changed: set[str] = set()
                    forgotten_events: dict[str, tuple[str, ...]] = {}
                    if assertion_route_keys:
                        candidates = await assertion_claims_for_events(db, normalized)
                        routed = {
                            key: claim for key, claim in candidates.items()
                            if key in assertion_route_keys
                        }
                        forgotten_events = await _forgotten_events_by_claim(
                            db,
                            target_kind=CorrectionTargetKind.ASSERTION,
                            claims=routed,
                            event_ids=normalized,
                        )
                        changed = await remove_assertion_evidence(
                            db,
                            claims=routed,
                            forgotten_by_claim=forgotten_events,
                            resolve_independent_evidence_keys=host.resolve_independent_evidence_keys,
                            preserve_lifecycle_for=assertion_route_keys.keys(),
                            now=now,
                        )
                    reconciled_assertions = await reconcile_assertion_promotion_after_forget(
                        db,
                        route_keys_by_assertion=assertion_route_keys,
                        now=now,
                    )
                    # A later cleanup can no longer discover these withdrawn memberships.
                    if routed:
                        await apply_correction_forget_barriers(
                            db,
                            forgotten_assertions=routed,
                            forgotten_edges={},
                            now=now,
                            permanently_block_claims=False,
                            cancel_reason="forget_event",
                            forget_kind="event",
                            effective_from=None,
                            effective_to=None,
                            assertion_event_ids_by_record=forgotten_events,
                        )
                    affected_subjects = await invalidate_forgotten_derivations(
                        db,
                        repository=MemoryCorrectionRepository(host.db_path),
                        forgotten_assertions={key: routed[key] for key in changed} | reconciled_assertions,
                        forgotten_edges={},
                        now=now,
                    )
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise
        for subject_key in affected_subjects:
            mark_subject_changed(host.db_path, subject_key)
        await rebuild_forgotten_subject_views(host=host, revisions=affected_subjects)
        return inserted

    async def forget_source_events(
        self,
        event_ids: Iterable[str],
        *,
        reason: str,
        persist_barrier: bool = True,
        retain_replay_barriers: bool = True,
    ) -> dict[str, int]:
        """Forget source events and govern whether their stable IDs may replay."""
        host = cast(_SourceEventForgettingHostProtocol, self)
        await host.initialize()
        normalized = normalize_source_event_ids(event_ids)
        if not normalized:
            return _empty_result()

        affected_subjects: dict[str, int] = {}
        result = _empty_result()
        async with host.memory_correction_job_guard():
            async with sqlite_connection_async(host.db_path) as db:
                db.row_factory = aiosqlite.Row
                await db.execute("BEGIN IMMEDIATE")
                try:
                    now = time.time()
                    if persist_barrier:
                        result["source_event_tombstones"] = await tombstone_source_event_ids(
                            db,
                            event_ids=normalized,
                            reason=reason,
                            created_at=now,
                        )
                    if retain_replay_barriers:
                        result["projection_jobs"] = await _complete_forgotten_projection_jobs(
                            db,
                            event_ids=normalized,
                            now=now,
                        )
                    else:
                        reimportable_event_ids = await _reimportable_source_event_ids(
                            db,
                            event_ids=normalized,
                        )
                        result["projection_jobs"] = await _release_reimportable_projection_jobs(
                            db,
                            event_ids=reimportable_event_ids,
                            now=now,
                        )
                        await _release_reimportable_event_forget_rules(
                            db,
                            event_ids=reimportable_event_ids,
                        )
                    assertion_route_keys = await assertion_route_keys_for_source_events(
                        db,
                        event_ids=normalized,
                    )
                    result.update(
                        await redact_grounded_claims_for_source_events(
                            db,
                            event_ids=normalized,
                            reason=reason,
                            now=now,
                        )
                    )
                    assertion_claims = await assertion_claims_for_events(db, normalized)
                    edge_claims = await relationship_claims_for_events(db, normalized)
                    assertion_events = await _forgotten_events_by_claim(
                        db,
                        target_kind=CorrectionTargetKind.ASSERTION,
                        claims=assertion_claims,
                        event_ids=normalized,
                    )
                    edge_events = await _forgotten_events_by_claim(
                        db,
                        target_kind=CorrectionTargetKind.EDGE,
                        claims=edge_claims,
                        event_ids=normalized,
                    )
                    changed_assertions = await remove_assertion_evidence(
                        db,
                        claims=assertion_claims,
                        forgotten_by_claim=assertion_events,
                        resolve_independent_evidence_keys=host.resolve_independent_evidence_keys,
                        preserve_lifecycle_for=assertion_route_keys.keys(),
                        now=now,
                    )
                    result["knowledge_graph"] += await remove_relationship_evidence(
                        db,
                        claims=edge_claims,
                        forgotten_by_claim=edge_events,
                        now=now,
                    )
                    result.update(
                        await forget_entity_evidence(
                            db,
                            event_ids=normalized,
                            now=now,
                        )
                    )
                    result.update(
                        await forget_experience_evidence(db, event_ids=normalized, now=now)
                    )
                    if retain_replay_barriers:
                        await apply_correction_forget_barriers(
                            db,
                            forgotten_assertions=assertion_claims,
                            forgotten_edges=edge_claims,
                            now=now,
                            permanently_block_claims=False,
                            cancel_reason="forget_event",
                            forget_kind="event",
                            effective_from=None,
                            effective_to=None,
                            assertion_event_ids_by_record=assertion_events,
                            edge_event_ids_by_record=edge_events,
                        )
                    correction_subjects = await revert_corrections_for_forgotten_source_events(
                        db,
                        event_ids=normalized,
                        now=now,
                    )
                    reconciled_assertions = await reconcile_assertion_promotion_after_forget(
                        db,
                        route_keys_by_assertion=assertion_route_keys,
                        now=now,
                    )
                    result["tom_trait_assertions"] += len(changed_assertions.union(reconciled_assertions))

                    forgotten_assertions = _claims_by_record_id(assertion_claims)
                    forgotten_assertions.update(reconciled_assertions)
                    affected_subjects = await invalidate_forgotten_derivations(
                        db,
                        repository=MemoryCorrectionRepository(host.db_path),
                        forgotten_assertions=forgotten_assertions,
                        forgotten_edges=_claims_by_record_id(edge_claims),
                        now=now,
                        explicit_subject_keys=correction_subjects,
                    )
                    result["event_entity_links"] = (
                        await host._stage_source_event_link_forget_on_connection(
                            db,
                            event_ids=normalized,
                            reason=reason,
                        )
                    )
                    stale_edge_ids = await stage_edge_vector_cleanup(db, updated_since=now)
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        await clean_invalidated_edge_vectors(host.db_path, host._edge_vector_index, stale_edge_ids)
        for subject_key in affected_subjects:
            mark_subject_changed(host.db_path, subject_key)
        await rebuild_forgotten_subject_views(host=host, revisions=affected_subjects)
        result["affected_subjects"] = len(affected_subjects)
        logger.info(
            "L2 source events forgotten",
            event_count=len(normalized),
            reason=reason,
            counts=result,
        )
        return result


def _empty_result() -> dict[str, int]:
    return {
        "source_event_tombstones": 0,
        "projection_jobs": 0,
        "event_entity_links": 0,
        "l2_claim_evidence": 0,
        "l2_claim_entity_refs": 0,
        "l2_grounded_claims": 0,
        "l2_claim_projection_outcomes": 0,
        "l2_pending_reviews": 0,
        "tom_trait_assertions": 0,
        "knowledge_graph": 0,
        "entity_mentions": 0,
        "entity_aliases": 0,
        "entity_name_evidence": 0,
        "entity_catalog": 0,
        "entity_facets": 0,
        "episodes": 0,
        "experiences": 0,
        "experience_drafts": 0,
        "experience_seeds": 0,
        "affected_subjects": 0,
    }


async def _complete_forgotten_projection_jobs(
    db: aiosqlite.Connection,
    *,
    event_ids: tuple[str, ...],
    now: float,
) -> int:
    event_json = _event_json(event_ids)
    async with db.execute(
        """
        SELECT DISTINCT batch_attempt_key
        FROM l2_projection_jobs
        WHERE event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
          AND status IN ('queued', 'running')
          AND batch_attempt_key IS NOT NULL
        """,
        (event_json,),
    ) as cursor:
        invalidated_attempt_keys = [str(row[0]) for row in await cursor.fetchall()]
    if invalidated_attempt_keys:
        placeholders = ", ".join("?" for _ in invalidated_attempt_keys)
        await db.execute(
            f"""
            UPDATE l2_projection_jobs
            SET status = 'pending',
                attempt_count = CASE
                    WHEN replay_requested = 1 THEN 0
                    ELSE MAX(attempt_count - 1, 0)
                END,
                lease_token = NULL, lease_heartbeat_at = NULL,
                batch_attempt_key = NULL, batch_descriptor_json = NULL,
                batch_bound_at = NULL,
                next_retry_at = NULL, terminal_at = NULL,
                replay_requested = 0,
                claimed_by = NULL, claimed_at = NULL,
                started_at = NULL, completed_at = NULL,
                last_error = 'projection_batch_invalidated_by_source_forgetting',
                updated_at = ?
            WHERE batch_attempt_key IN ({placeholders})
              AND event_id NOT IN (
                  SELECT CAST(value AS TEXT) FROM json_each(?)
              )
              AND status IN ('queued', 'running')
            """,
            (now, *invalidated_attempt_keys, event_json),
        )
    cursor = await db.execute(
        """
        UPDATE l2_projection_jobs
        SET status = 'completed', lease_token = NULL, lease_heartbeat_at = NULL,
            batch_attempt_key = NULL, batch_descriptor_json = NULL,
            batch_bound_at = NULL,
            next_retry_at = NULL, terminal_at = NULL,
            claimed_by = NULL, claimed_at = NULL,
            started_at = NULL, completed_at = ?,
            last_error = 'source_event_forgotten', updated_at = ?
        WHERE event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
          AND status != 'completed'
        """,
        (now, now, event_json),
    )
    return max(int(cursor.rowcount or 0), 0)


async def _release_reimportable_projection_jobs(
    db: aiosqlite.Connection,
    *,
    event_ids: tuple[str, ...],
    now: float,
) -> int:
    """Remove selected queue identities after invalidating shared active batches."""

    if not event_ids:
        return 0
    await _complete_forgotten_projection_jobs(
        db,
        event_ids=event_ids,
        now=now,
    )
    cursor = await db.execute(
        """
        DELETE FROM l2_projection_jobs
        WHERE event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
        """,
        (_event_json(event_ids),),
    )
    return max(int(cursor.rowcount or 0), 0)


async def _release_reimportable_event_forget_rules(
    db: aiosqlite.Connection,
    *,
    event_ids: tuple[str, ...],
) -> None:
    """Release only event-scoped L2 replay rules attached to selected evidence."""

    if not event_ids:
        return
    event_json = _event_json(event_ids)
    async with db.execute(
        """
        SELECT DISTINCT rules.rule_id
        FROM memory_forget_claim_rules AS rules
        JOIN memory_forget_evidence_events AS evidence
          ON evidence.rule_id = rules.rule_id
        WHERE rules.forget_kind = 'event'
          AND evidence.event_id IN (
              SELECT CAST(value AS TEXT) FROM json_each(?)
          )
        ORDER BY rules.rule_id
        """,
        (event_json,),
    ) as cursor:
        rule_ids = tuple(str(row[0]) for row in await cursor.fetchall())
    if not rule_ids:
        return
    rule_json = json.dumps(rule_ids, ensure_ascii=False, separators=(",", ":"))
    await db.execute(
        """
        DELETE FROM memory_forget_evidence_events
        WHERE rule_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
          AND event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
        """,
        (rule_json, event_json),
    )
    await db.execute(
        """
        DELETE FROM memory_correction_forget_barriers
        WHERE rule_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
          AND NOT EXISTS (
              SELECT 1
              FROM memory_forget_evidence_events AS evidence
              WHERE evidence.rule_id = memory_correction_forget_barriers.rule_id
          )
        """,
        (rule_json,),
    )
    await db.execute(
        """
        DELETE FROM memory_forget_claim_rules
        WHERE forget_kind = 'event'
          AND rule_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
          AND NOT EXISTS (
              SELECT 1
              FROM memory_forget_evidence_events AS evidence
              WHERE evidence.rule_id = memory_forget_claim_rules.rule_id
          )
        """,
        (rule_json,),
    )


async def _reimportable_source_event_ids(
    db: aiosqlite.Connection,
    *,
    event_ids: tuple[str, ...],
) -> tuple[str, ...]:
    """Exclude events already protected by any permanent replay tombstone."""

    if not event_ids:
        return ()
    async with db.execute(
        """
        SELECT CAST(candidate.value AS TEXT)
        FROM json_each(?) AS candidate
        WHERE NOT EXISTS (
            SELECT 1
            FROM memory_source_event_tombstones AS tombstones
            WHERE tombstones.event_id = CAST(candidate.value AS TEXT)
        )
        ORDER BY CAST(candidate.value AS TEXT)
        """,
        (_event_json(event_ids),),
    ) as cursor:
        return tuple(str(row[0]) for row in await cursor.fetchall())


async def _forgotten_events_by_claim(
    db: aiosqlite.Connection,
    *,
    target_kind: CorrectionTargetKind,
    claims: Mapping[str, ForgottenClaim],
    event_ids: tuple[str, ...],
) -> dict[str, tuple[str, ...]]:
    if not claims:
        return {}
    fingerprints = sorted({claim.claim_fingerprint for claim in claims.values()})
    ledger_hits: dict[str, set[str]] = {}
    async with db.execute(
        """
        SELECT evidence.claim_fingerprint, evidence.event_id
        FROM memory_claim_evidence_events AS evidence
        WHERE evidence.target_kind = ?
          AND evidence.claim_fingerprint IN (SELECT value FROM json_each(?))
          AND (evidence.event_id IN (SELECT value FROM json_each(?))
               OR EXISTS (SELECT 1 FROM memory_source_event_tombstones AS tombstone
                          WHERE tombstone.event_id = evidence.event_id))
        """,
        (target_kind.value, json.dumps(fingerprints), _event_json(event_ids)),
    ) as cursor:
        for fingerprint, event_id in await cursor.fetchall():
            ledger_hits.setdefault(fingerprint, set()).add(event_id)

    correction_ids = {identifier for claim in claims.values() for identifier in claim.correction_ids}
    correction_sources: dict[str, str] = {}
    if correction_ids:
        async with db.execute(
            """
            SELECT correction_id, source_event_id FROM memory_corrections
            WHERE correction_id IN (SELECT value FROM json_each(?))
              AND source_event_id IS NOT NULL
            """,
            (json.dumps(sorted(correction_ids)),),
        ) as cursor:
            correction_sources = {
                identifier: event.strip() for identifier, event in await cursor.fetchall()
            }

    direct_ids = {event_id for claim in claims.values() for event_id in claim.evidence_event_ids}
    direct_ids.update(correction_sources.values())
    governed = set(event_ids) | await source_event_tombstone_ids(db, direct_ids)
    result: dict[str, tuple[str, ...]] = {}
    for key, claim in claims.items():
        direct = set(claim.evidence_event_ids)
        direct.update(
            correction_sources[cid] for cid in claim.correction_ids if cid in correction_sources
        )
        forgotten = (direct & governed).union(ledger_hits.get(claim.claim_fingerprint, ()))
        if forgotten:
            result[key] = tuple(sorted(forgotten))
    return result


def _claims_by_record_id(
    claims: Mapping[str, ForgottenClaim],
) -> dict[str, ForgottenClaim]:
    result: dict[str, ForgottenClaim] = {}
    for claim in claims.values():
        result.setdefault(claim.record_id, claim)
    return result


def _event_json(event_ids: tuple[str, ...]) -> str:
    return json.dumps(event_ids, ensure_ascii=False, separators=(",", ":"))


__all__ = ["L2StoreSourceEventForgettingMixin"]

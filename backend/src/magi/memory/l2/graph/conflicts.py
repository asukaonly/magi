"""Graph-conflict persistence and resolution helpers for the L2 cognition store."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Dict, List, Mapping

import aiosqlite

from ....core.logger import get_logger
from ....core.sqlite import sqlite_connection_async
from ..corrections.cache_signals import mark_subject_changed
from ..corrections.fingerprints import relationship_claim_fingerprint, relationship_slot_key
from ..corrections.repository import MemoryCorrectionRepository
from ..graph_conflicts import (
    GraphConflictRule,
    build_exclusive_group_index,
    build_graph_conflict_matrix,
    iter_opposite_predicates,
    relationship_predicate_slot,
)
from ..storage.database import CognitionDatabase
from .relationship_rekey_coordinator import RelationshipIdentityRekeyCoordinator
from .relationship_rekey_history import refresh_relationship_governance_history_for_predicate
from .rule_convergence import converge_existing_graph_conflicts
from .versions import append_knowledge_graph_version

logger = get_logger(__name__)


class GraphConflictRepository:
    """Resolve mutually exclusive graph facts and manage persisted conflict rules."""

    def __init__(
        self,
        database: CognitionDatabase,
        seed_rules: Mapping[str, GraphConflictRule | Mapping[str, Any]] | None,
    ) -> None:
        self._database = database
        self._seed_graph_conflict_rules = build_graph_conflict_matrix(seed_rules)
        self._rules = dict(self._seed_graph_conflict_rules)
        self._exclusive_group_index = build_exclusive_group_index(self._rules)
        self._graph_conflict_rule_lock = asyncio.Lock()

    @property
    def rules(self) -> Mapping[str, GraphConflictRule]:
        return self._rules

    async def resolve_graph_conflicts(
        self,
        *,
        db: aiosqlite.Connection,
        triple_id: str,
        subject_id: str,
        predicate: str,
        object_id: str,
        scope_key: str,
        observed_at: float,
        now: float,
    ) -> None:
        rule = self._rules.get(predicate)
        if rule is None:
            return

        for opposite_predicate in iter_opposite_predicates(rule):
            await self._apply_graph_status(
                db=db,
                status=self._status_from_action(rule.opposite_resolution),
                triple_id=triple_id,
                observed_at=observed_at,
                now=now,
                query="""
                UPDATE knowledge_graph
                SET status = ?, deprecated_by = ?, deprecated_at = ?, updated_at = ?,
                    valid_to = CASE WHEN ? = 'deprecated' THEN ? ELSE valid_to END
                WHERE subject_id = ? AND object_id = ? AND predicate = ?
                  AND scope_key = ? AND triple_id != ? AND status = 'active'
                  AND (valid_from IS NULL OR valid_from <= ?)
                  AND (valid_to IS NULL OR valid_to > ?)
                  AND (expires_at IS NULL OR expires_at > ?)
                """,
                args=(
                    subject_id,
                    object_id,
                    opposite_predicate,
                    scope_key,
                    triple_id,
                    observed_at,
                    observed_at,
                    observed_at,
                ),
            )

        if not rule.exclusive_group:
            return

        group_predicates = self._exclusive_group_index.get(rule.exclusive_group, ())
        if not group_predicates:
            return

        placeholders = ", ".join("?" for _ in group_predicates)
        await self._apply_graph_status(
            db=db,
            status=self._status_from_action(rule.exclusive_resolution),
            triple_id=triple_id,
            observed_at=observed_at,
            now=now,
            query=f"""
            UPDATE knowledge_graph
            SET status = ?, deprecated_by = ?, deprecated_at = ?, updated_at = ?,
                    valid_to = CASE WHEN ? = 'deprecated' THEN ? ELSE valid_to END
            WHERE subject_id = ? AND predicate IN ({placeholders})
              AND scope_key = ? AND triple_id != ? AND status = 'active'
              AND (predicate != ? OR object_id != ?)
              AND (valid_from IS NULL OR valid_from <= ?)
              AND (valid_to IS NULL OR valid_to > ?)
              AND (expires_at IS NULL OR expires_at > ?)
            """,
            args=(
                subject_id,
                *group_predicates,
                scope_key,
                triple_id,
                predicate,
                object_id,
                observed_at,
                observed_at,
                observed_at,
            ),
        )

    async def _apply_graph_status(
        self,
        *,
        db: aiosqlite.Connection,
        status: str,
        triple_id: str,
        observed_at: float,
        now: float,
        query: str,
        args: tuple[Any, ...],
    ) -> None:
        cursor = await db.execute(
            query,
            (
                status,
                triple_id,
                observed_at,
                now,
                status,
                observed_at,
                *args,
            ),
        )
        if int(cursor.rowcount or 0) > 0:
            async with db.execute(
                """
                SELECT triple_id FROM knowledge_graph
                WHERE deprecated_by = ? AND deprecated_at = ?
                """,
                (triple_id, observed_at),
            ) as affected_cursor:
                affected_ids = [str(row[0]) for row in await affected_cursor.fetchall()]
            for affected_id in affected_ids:
                await append_knowledge_graph_version(
                    db,
                    triple_id=affected_id,
                    created_at=now,
                )
            logger.debug(
                "L2 graph conflict applied",
                source_triple_id=triple_id,
                next_status=status,
                affected_count=int(cursor.rowcount or 0),
            )

    @staticmethod
    def _status_from_action(action: str) -> str:
        if action == "mark_conflicted":
            return "conflicted"
        return "deprecated"

    async def reload_on_connection(self, db: aiosqlite.Connection) -> None:
        db.row_factory = aiosqlite.Row
        rules = build_graph_conflict_matrix(self._seed_graph_conflict_rules)
        async with db.execute(
            """
            SELECT predicate, opposite_predicates, opposite_resolution,
                   exclusive_group, exclusive_scope, exclusive_resolution
            FROM graph_conflict_rules
            ORDER BY predicate ASC
            """
        ) as cursor:
            rows = await cursor.fetchall()
        for row in rows:
            rule = GraphConflictRule.from_mapping(dict(row))
            rules[rule.predicate] = rule

        self._rules = rules
        self._exclusive_group_index = build_exclusive_group_index(self._rules)

    async def list_graph_conflict_rules(self) -> List[Dict[str, Any]]:
        """List graph conflict rules from the persisted matrix."""
        await self._database.initialize()
        return [rule.to_record() for _, rule in sorted(self._rules.items())]

    async def upsert_graph_conflict_rule(
        self,
        rule: GraphConflictRule | Mapping[str, Any],
    ) -> Dict[str, Any]:
        """Persist and activate a graph conflict rule."""
        async with self._graph_conflict_rule_lock:
            return await self._upsert_graph_conflict_rule_locked(rule)

    async def _upsert_graph_conflict_rule_locked(
        self,
        rule: GraphConflictRule | Mapping[str, Any],
    ) -> Dict[str, Any]:
        normalized = (
            rule if isinstance(rule, GraphConflictRule) else GraphConflictRule.from_mapping(rule)
        )
        now = time.time()
        await self._database.initialize()
        previous_rules = dict(self._rules)
        previous_exclusive_index = dict(self._exclusive_group_index)
        next_rules = dict(previous_rules)
        next_rules[normalized.predicate] = normalized
        affected_subjects: set[str] = set()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    """
                    INSERT INTO graph_conflict_rules(
                        predicate, opposite_predicates, opposite_resolution, exclusive_group,
                        exclusive_scope, exclusive_resolution, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(predicate) DO UPDATE SET
                        opposite_predicates = excluded.opposite_predicates,
                        opposite_resolution = excluded.opposite_resolution,
                        exclusive_group = excluded.exclusive_group,
                        exclusive_scope = excluded.exclusive_scope,
                        exclusive_resolution = excluded.exclusive_resolution,
                        updated_at = excluded.updated_at
                    """,
                    (
                        normalized.predicate,
                        json.dumps(list(normalized.opposite_predicates), ensure_ascii=False),
                        normalized.opposite_resolution,
                        normalized.exclusive_group,
                        normalized.exclusive_scope,
                        normalized.exclusive_resolution,
                        now,
                        now,
                    ),
                )
                # Converge before identity rekeying: rekey reconciliation can
                # apply the new rule, which must not hide an ambiguous pair of
                # user-authoritative claims from the safety check.
                convergence = await converge_existing_graph_conflicts(
                    db,
                    rule=normalized,
                    rules=next_rules,
                    now=now,
                )
                async with db.execute(
                    """
                    SELECT triple_id, subject_id, predicate, object_id, slot_key,
                           claim_fingerprint, scope_key
                    FROM knowledge_graph
                    WHERE predicate = ?
                    ORDER BY triple_id
                    """,
                    (normalized.predicate,),
                ) as cursor:
                    affected_edges = await cursor.fetchall()
                for edge in affected_edges:
                    expected_slot = relationship_slot_key(
                        subject_id=str(edge["subject_id"]),
                        predicate=str(edge["predicate"]),
                        object_id=str(edge["object_id"]),
                        predicate_slot=relationship_predicate_slot(
                            next_rules,
                            predicate=str(edge["predicate"]),
                            object_id=str(edge["object_id"]),
                        ),
                    )
                    expected_fingerprint = relationship_claim_fingerprint(
                        slot_key_value=expected_slot,
                        subject_id=str(edge["subject_id"]),
                        predicate=str(edge["predicate"]),
                        object_id=str(edge["object_id"]),
                        scope_key_value=str(edge["scope_key"] or "global"),
                    )
                    if (
                        str(edge["slot_key"] or "") == expected_slot
                        and str(edge["claim_fingerprint"] or "") == expected_fingerprint
                    ):
                        continue
                    await RelationshipIdentityRekeyCoordinator(db).rekey(
                        source_triple_id=str(edge["triple_id"]),
                        subject_id=str(edge["subject_id"]),
                        predicate=str(edge["predicate"]),
                        object_id=str(edge["object_id"]),
                        now=now,
                    )
                await refresh_relationship_governance_history_for_predicate(
                    db,
                    predicate=normalized.predicate,
                )
                if convergence.loser_ids:
                    repository = MemoryCorrectionRepository(self._database.db_path)
                    l3_subjects = await repository.invalidate_l3_insights_on_connection(
                        db,
                        source_kind="edge",
                        source_ids=convergence.loser_ids,
                        subject_keys=convergence.subject_keys,
                        updated_at=now,
                    )
                    affected_subjects.update(convergence.subject_keys)
                    affected_subjects.update(l3_subjects)
                    for subject_key in sorted(affected_subjects):
                        await repository.bump_subject_revision(
                            db,
                            subject_key=subject_key,
                            updated_at=now,
                        )
                await self.reload_on_connection(db)
                await db.commit()
            except Exception:
                await db.rollback()
                self._rules = previous_rules
                self._exclusive_group_index = previous_exclusive_index
                raise
        for subject_key in sorted(affected_subjects):
            mark_subject_changed(self._database.db_path, subject_key)
        return normalized.to_record()

    def relationship_slot_key_for(
        self,
        *,
        subject_id: str,
        predicate: str,
        object_id: str,
    ) -> str:
        """Return the governed slot for a relationship candidate."""
        normalized_predicate = str(predicate).strip().upper()
        return str(
            relationship_slot_key(
                subject_id=subject_id,
                predicate=normalized_predicate,
                object_id=object_id,
                predicate_slot=relationship_predicate_slot(
                    self._rules,
                    predicate=normalized_predicate,
                    object_id=object_id,
                ),
            )
        )

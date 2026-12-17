"""ToM assertion retrieval helpers for the L2 cognition store."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Mapping
from typing import Any, Dict, List, Optional

import aiosqlite

from ....core.sqlite import sqlite_connection_async
from ....core.sqlite_reads import fetch_sqlite_rows
from ...sql_search import build_like_search_clause
from ..assertions.state_machine import RETRIEVAL_EXCLUDED_STATUSES
from ..corrections.fingerprints import scope_matches, scope_specificity
from ..storage.database import CognitionDatabase
from ..storage.rows import assertion_row_to_dict
from .assertion_targets import correction_target_search_clause, hydrate_assertion_targets
from .common import (
    bounded_committed_candidates_sql,
    bounded_normal_candidates_sql,
    bounded_scoped_candidate_limit,
    committed_situation_change_head_sql,
    matching_scope_keys,
    pending_situation_change_exists_sql,
    select_bounded_committed_candidates,
    select_governed_range_rows,
)
from .knowledge_filters import (
    ASSERTION_FACT_SQL,
    ASSERTION_STATUS_GROUP_SQL,
    KnowledgeStatusGroup,
    PendingAssertionScope,
    pending_assertion_clause,
    status_group_clause,
)

_ASSERTION_SLOT_SQL = (
    "COALESCE(NULLIF(slot_key, ''), entity_type || char(31) || entity_id || char(31) "
    "|| trait_name || char(31) || target_entity_id)"
)

CURRENT_EXCLUDED_STATUSES = ("superseded", *RETRIEVAL_EXCLUDED_STATUSES)
_FORGOTTEN_ASSERTION_EXCLUSION_SQL = " AND COALESCE(authority_ref, '') NOT LIKE 'forget:%'"


def _excluded_status_clause(*, include_superseded: bool = False) -> tuple[str, list[str]]:
    """SQL fragment + params excluding non-current assertion statuses."""
    statuses = RETRIEVAL_EXCLUDED_STATUSES if include_superseded else CURRENT_EXCLUDED_STATUSES
    placeholders = ", ".join("?" for _ in statuses)
    return f" AND status NOT IN ({placeholders})", list(statuses)


def _assertion_list_search_clause(search_query: str | None) -> tuple[str, list[Any]]:
    """Search assertion content and catalog names with identical list/count filters."""
    raw_clause, raw_args = build_like_search_clause(
        [
            "assertion_id",
            "entity_id",
            "entity_type",
            "trait_family",
            "trait_name",
            "trait_value",
            "evidence_events",
            "source_domain",
            "inference_depth",
            "validation_state",
            "target_entity_id", "target_entity_type", "target_scope",
            "temporal_scope",
            "context_ref_id",
            "status",
            "superseded_by",
            "memory_subdomain",
            "natural_summary",
        ],
        search_query,
    )
    if not raw_clause:
        return "", []
    literal_clause, literal_args = correction_target_search_clause(search_query or "")
    name_clause, name_args = build_like_search_clause(["catalog.canonical_name"], search_query)
    return (
        " AND (" + raw_clause.removeprefix(" AND ")
        + " OR EXISTS (SELECT 1 FROM entity_catalog AS catalog"
        + " WHERE catalog.entity_id IN (tom_trait_assertions.entity_id, tom_trait_assertions.target_entity_id)"
        + name_clause + ")" + literal_clause + ")",
        [*raw_args, *name_args, *literal_args],
    )


class AssertionQueries:
    """Read and batch-query ToM assertions."""

    def __init__(self, database: CognitionDatabase) -> None:
        self._database = database

    async def list_current_assertions(
        self,
        *,
        entity_id: str | None = None,
        entity_ids: List[str] | None = None,
        slot_keys: list[str] | None = None,
        entity_type: str | None = None,
        trait_families: List[str] | None = None,
        validation_states: List[str] | None = None,
        target_entity_id: str | None = None,
        context_scope: Mapping[str, Any] | None = None,
        effective_at: float | None = None,
        effective_range: tuple[float | None, float | None] | None = None,
        include_expired: bool = False,
        committed_only: bool | None = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Return governed assertions that are valid at one point in time.

        This is the product-facing assertion read boundary. Lifecycle state,
        validity interval, expiration, and correction scope are applied before
        one winner per slot is selected. A superseded row is eligible only when
        it has an explicit ``valid_to`` and the requested point precedes it;
        this keeps future-dated situation changes continuous without reviving
        legacy superseded rows that have no governed validity interval.
        """
        await self._database.initialize()
        at = float(effective_at if effective_at is not None else time.time())
        read_committed_only = (
            effective_at is None and effective_range is None
            if committed_only is None
            else bool(committed_only)
        )
        committed_current_read = read_committed_only and effective_range is None
        requested_scope = dict(context_scope or {})
        query = f"SELECT * FROM tom_trait_assertions WHERE {ASSERTION_FACT_SQL}"
        args: list[Any] = []
        committed_normal_clauses: list[str] = []
        committed_normal_args: list[Any] = []
        normal_query: str | None = None
        probe_base_query: str | None = None
        probe_base_args: tuple[Any, ...] | None = None
        if entity_id:
            query += " AND entity_id = ?"
            args.append(entity_id)
        if entity_ids:
            unique_entity_ids = list(dict.fromkeys(str(item) for item in entity_ids if item))
            if not unique_entity_ids:
                return []
            placeholders = ", ".join("?" for _ in unique_entity_ids)
            query += f" AND entity_id IN ({placeholders})"
            args.extend(unique_entity_ids)
        if slot_keys is not None:
            if not slot_keys:
                return []
            placeholders = ", ".join("?" for _ in slot_keys)
            query += f" AND {_ASSERTION_SLOT_SQL} IN ({placeholders})"
            args.extend(slot_keys)
        if entity_type:
            query += " AND entity_type = ?"
            args.append(entity_type)
        if trait_families:
            placeholders = ", ".join("?" for _ in trait_families)
            query += f" AND trait_family IN ({placeholders})"
            args.extend(str(item).strip().lower() for item in trait_families)
        if validation_states:
            placeholders = ", ".join("?" for _ in validation_states)
            validation_args = [str(item).strip() for item in validation_states]
            if committed_current_read:
                committed_normal_clauses.append(
                    f"governed_candidate.validation_state IN ({placeholders})"
                )
                committed_normal_args.extend(validation_args)
            else:
                query += f" AND validation_state IN ({placeholders})"
                args.extend(validation_args)
        if target_entity_id:
            query += " AND target_entity_id = ?"
            args.append(target_entity_id)
        status_sql, status_args = _excluded_status_clause(include_superseded=True)
        query += status_sql
        args.extend(status_args)
        query += " AND (status != 'superseded' OR valid_to IS NOT NULL)"
        if effective_range is None:
            if committed_current_read:
                pending_replacement = pending_situation_change_exists_sql(
                    target_kind="assertion",
                    row_id_sql="governed_candidate.assertion_id",
                    identity_column="replacement_target_id",
                    authority_ref_sql="governed_candidate.authority_ref",
                )
                committed_normal_clauses.extend(
                    (
                        "(governed_candidate.valid_from IS NULL "
                        "OR governed_candidate.valid_from <= ?)",
                        f"NOT ({pending_replacement})",
                        "(governed_candidate.valid_to IS NULL "
                        "OR governed_candidate.valid_to > ?)",
                    )
                )
                committed_normal_args.extend((at, at))
                if not include_expired:
                    committed_normal_clauses.append(
                        "(governed_candidate.expires_at IS NULL "
                        "OR governed_candidate.expires_at > ?)"
                    )
                    committed_normal_args.append(at)
            else:
                query += " AND (valid_from IS NULL OR valid_from <= ?)"
                query += " AND (valid_to IS NULL OR valid_to > ?)"
                args.extend((at, at))
                if not include_expired:
                    query += " AND (expires_at IS NULL OR expires_at > ?)"
                    args.append(at)
        else:
            range_start, range_end = effective_range
            if range_end is not None:
                query += " AND (valid_from IS NULL OR valid_from <= ?)"
                args.append(float(range_end))
            if range_start is not None:
                query += " AND (valid_to IS NULL OR valid_to > ?)"
                args.append(float(range_start))
                if not include_expired:
                    query += " AND (expires_at IS NULL OR expires_at > ?)"
                    args.append(float(range_start))
        if not requested_scope:
            query += " AND scope_key = 'global'"
            candidate_limit = max(1, int(limit)) * 4
            committed_ordering = "governed_candidate.updated_at DESC"
            if not committed_current_read:
                query += " ORDER BY updated_at DESC"
                query += " LIMIT ?"
                args.append(candidate_limit)
        else:
            eligible_scope_keys = matching_scope_keys(requested_scope)
            placeholders = ", ".join("?" for _ in eligible_scope_keys)
            query += f" AND scope_key IN ({placeholders})"
            args.extend(eligible_scope_keys)
            candidate_limit = (
                max(1, int(limit)) * 4 if slot_keys is not None
                else bounded_scoped_candidate_limit(limit)
            )
            committed_ordering = (
                "json_array_length(governed_candidate.scope_json, '$.all_of') DESC, "
                "governed_candidate.updated_at DESC"
            )
            if not committed_current_read:
                query += (
                    " ORDER BY json_array_length(scope_json, '$.all_of') DESC,"
                    " updated_at DESC LIMIT ?"
                )
                args.append(candidate_limit)

        if committed_current_read:
            probe_base_query = query
            probe_base_args = tuple(args)
            committed_head = committed_situation_change_head_sql(
                target_kind="assertion",
                row_id_sql="governed_candidate.assertion_id",
                authority_ref_sql="governed_candidate.authority_ref",
            )
            normal_query = bounded_normal_candidates_sql(
                base_sql=query,
                normal_eligibility_sql=" AND ".join(committed_normal_clauses),
                ordering_sql=committed_ordering,
            )
            query = bounded_committed_candidates_sql(
                base_sql=query,
                committed_head_sql=committed_head,
                normal_eligibility_sql=" AND ".join(committed_normal_clauses),
                ordering_sql=committed_ordering,
            )
            args.extend((*committed_normal_args, candidate_limit))

        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            if committed_current_read:
                assert normal_query is not None
                assert probe_base_query is not None
                assert probe_base_args is not None
                rows = await select_bounded_committed_candidates(
                    db,
                    target_kind="assertion",
                    identity_field="assertion_id",
                    probe_base_sql=probe_base_query,
                    probe_base_args=probe_base_args,
                    normal_sql=normal_query,
                    committed_sql=query,
                    args=tuple(args),
                )
            else:
                async with db.execute(query, tuple(args)) as cursor:
                    rows = await cursor.fetchall()

        assertions = [assertion_row_to_dict(row) for row in rows]
        assertions = [
            assertion
            for assertion in assertions
            if scope_matches(assertion.get("scope"), requested_scope)
        ]
        if committed_current_read:
            if not include_expired:
                assertions = [
                    assertion
                    for assertion in assertions
                    if assertion.get("expires_at") is None
                    or float(assertion["expires_at"]) > at
                ]
            if validation_states:
                allowed_validation_states = {str(item).strip() for item in validation_states}
                assertions = [
                    assertion
                    for assertion in assertions
                    if str(assertion.get("validation_state") or "")
                    in allowed_validation_states
                ]
        assertions.sort(
            key=lambda assertion: (
                scope_specificity(assertion.get("scope")),
                float(assertion.get("updated_at") or 0.0),
            ),
            reverse=True,
        )

        if effective_range is not None:
            return select_governed_range_rows(
                assertions,
                identity_field="assertion_id",
                range_start=effective_range[0],
                range_end=effective_range[1],
                include_expired=include_expired,
                limit=limit,
            )

        current_by_slot: dict[str, Dict[str, Any]] = {}
        for assertion in assertions:
            slot = assertion["slot_key"] or "\x1f".join(
                (
                    assertion["entity_type"],
                    assertion["entity_id"],
                    assertion["trait_name"],
                    assertion["target_entity_id"],
                )
            )
            current_by_slot.setdefault(slot, assertion)
            if len(current_by_slot) >= limit:
                break
        return list(current_by_slot.values())

    async def iter_current_assertions(
        self,
        *,
        entity_ids: list[str] | None = None,
        trait_families: list[str] | None = None,
        validation_states: list[str] | None = None,
        target_entity_id: str | None = None,
        context_scope: Mapping[str, Any] | None = None,
        effective_at: float | None = None,
        effective_range: tuple[float | None, float | None] | None = None,
        committed_only: bool = True,
        page_size: int = 64,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """Visit every governed slot without a recency-based candidate cutoff.

        The keyset cursor enumerates slot identities, never raw answer candidates.
        All versions of each page's slots cross the existing governance boundary
        before a caller can score them. A slot is never split across pages, so a
        losing global/older value cannot win merely by matching the query better.
        """
        await self._database.initialize()
        page_size = max(1, int(page_size))
        at = float(effective_at if effective_at is not None else time.time())
        scope = dict(context_scope or {})
        where = ["1=1"]
        args: list[Any] = []
        for field, values in (("entity_id", entity_ids), ("trait_family", trait_families)):
            if values is not None:
                values = list(dict.fromkeys(values))
                if not values:
                    return
                placeholders = ", ".join("?" for _ in values)
                where.append(f"{field} IN ({placeholders})")
                args.extend(values)
        if target_entity_id:
            where.append("target_entity_id = ?")
            args.append(target_entity_id)
        scope_keys = matching_scope_keys(scope) if scope else ["global"]
        placeholders = ", ".join("?" for _ in scope_keys)
        where.append(f"scope_key IN ({placeholders})")
        args.extend(scope_keys)
        cursor: str | None = None
        while True:
            page_where = list(where)
            page_args = list(args)
            if cursor is not None:
                page_where.append(f"{_ASSERTION_SLOT_SQL} > ?")
                page_args.append(cursor)
            sql = (
                f"SELECT {_ASSERTION_SLOT_SQL} AS recall_slot, COUNT(*) AS row_count "
                f"FROM tom_trait_assertions WHERE {' AND '.join(page_where)} "
                "GROUP BY recall_slot ORDER BY recall_slot LIMIT ?"
            )
            async with sqlite_connection_async(self._database.db_path) as db:
                async with db.execute(sql, (*page_args, page_size)) as result:
                    slots = await result.fetchall()
            if not slots:
                return
            cursor = str(slots[-1][0])
            # The data-derived bound includes every version of these slots;
            # it is not a global candidate cap or a query-independent top-K.
            row_count = sum(int(row[1]) for row in slots)
            governed = await self.list_current_assertions(
                entity_ids=entity_ids, slot_keys=[str(row[0]) for row in slots],
                trait_families=trait_families, validation_states=validation_states,
                target_entity_id=target_entity_id, context_scope=scope,
                effective_at=at, effective_range=effective_range,
                committed_only=committed_only, limit=row_count,
            )
            for start in range(0, len(governed), page_size):
                page = governed[start:start + page_size]
                await hydrate_assertion_targets(
                    self._database.db_path, page, effective_at=at, effective_range=effective_range,
                )
                yield page

    async def batch_list_current_assertions(
        self,
        *,
        entity_ids: List[str],
        entity_type: str | None = None,
        trait_families: List[str] | None = None,
        validation_states: List[str] | None = None,
        target_entity_id: str | None = None,
        context_scope: Mapping[str, Any] | None = None,
        effective_at: float | None = None,
        effective_range: tuple[float | None, float | None] | None = None,
        include_expired: bool = False,
        committed_only: bool | None = None,
        limit_per_entity: int = 100,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Return governed assertions for many entities using one SQL query."""
        await self._database.initialize()
        unique_ids = list(dict.fromkeys(str(item) for item in entity_ids if item))
        if not unique_ids:
            return {}

        at = float(effective_at if effective_at is not None else time.time())
        read_committed_only = (
            effective_at is None and effective_range is None
            if committed_only is None
            else bool(committed_only)
        )
        committed_current_read = read_committed_only and effective_range is None
        requested_scope = dict(context_scope or {})
        requested_limit = max(1, int(limit_per_entity))
        query = f"SELECT assertions.* FROM tom_trait_assertions AS assertions WHERE {ASSERTION_FACT_SQL}"
        args: list[Any] = []
        committed_normal_clauses: list[str] = []
        committed_normal_args: list[Any] = []
        normal_ranked_query: str | None = None
        probe_base_query: str | None = None
        probe_base_args: tuple[Any, ...] | None = None
        query += " AND assertions.entity_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))"
        args.append(json.dumps(unique_ids, ensure_ascii=False, separators=(",", ":")))
        if entity_type:
            query += " AND assertions.entity_type = ?"
            args.append(entity_type)
        if trait_families:
            placeholders = ", ".join("?" for _ in trait_families)
            query += f" AND assertions.trait_family IN ({placeholders})"
            args.extend(str(item).strip().lower() for item in trait_families)
        if validation_states:
            placeholders = ", ".join("?" for _ in validation_states)
            validation_args = [str(item).strip() for item in validation_states]
            if committed_current_read:
                committed_normal_clauses.append(
                    f"governed_candidate.validation_state IN ({placeholders})"
                )
                committed_normal_args.extend(validation_args)
            else:
                query += f" AND assertions.validation_state IN ({placeholders})"
                args.extend(validation_args)
        if target_entity_id:
            query += " AND assertions.target_entity_id = ?"
            args.append(target_entity_id)
        status_sql, status_args = _excluded_status_clause(include_superseded=True)
        query += status_sql
        args.extend(status_args)
        query += " AND (assertions.status != 'superseded' OR assertions.valid_to IS NOT NULL)"
        if effective_range is None:
            if committed_current_read:
                pending_replacement = pending_situation_change_exists_sql(
                    target_kind="assertion",
                    row_id_sql="governed_candidate.assertion_id",
                    identity_column="replacement_target_id",
                    authority_ref_sql="governed_candidate.authority_ref",
                )
                committed_normal_clauses.extend(
                    (
                        "(governed_candidate.valid_from IS NULL "
                        "OR governed_candidate.valid_from <= ?)",
                        f"NOT ({pending_replacement})",
                        "(governed_candidate.valid_to IS NULL "
                        "OR governed_candidate.valid_to > ?)",
                    )
                )
                committed_normal_args.extend((at, at))
                if not include_expired:
                    committed_normal_clauses.append(
                        "(governed_candidate.expires_at IS NULL "
                        "OR governed_candidate.expires_at > ?)"
                    )
                    committed_normal_args.append(at)
            else:
                query += " AND (assertions.valid_from IS NULL OR assertions.valid_from <= ?)"
                query += " AND (assertions.valid_to IS NULL OR assertions.valid_to > ?)"
                args.extend((at, at))
                if not include_expired:
                    query += " AND (assertions.expires_at IS NULL OR assertions.expires_at > ?)"
                    args.append(at)
        else:
            range_start, range_end = effective_range
            if range_end is not None:
                query += " AND (assertions.valid_from IS NULL OR assertions.valid_from <= ?)"
                args.append(float(range_end))
            if range_start is not None:
                query += " AND (assertions.valid_to IS NULL OR assertions.valid_to > ?)"
                args.append(float(range_start))
                if not include_expired:
                    query += " AND (assertions.expires_at IS NULL OR assertions.expires_at > ?)"
                    args.append(float(range_start))
        if not requested_scope:
            query += " AND assertions.scope_key = 'global'"
            ordering = "assertions.updated_at DESC"
            committed_ordering = "governed_candidate.updated_at DESC"
            candidate_limit = requested_limit * 4
        else:
            eligible_scope_keys = matching_scope_keys(requested_scope)
            placeholders = ", ".join("?" for _ in eligible_scope_keys)
            query += f" AND assertions.scope_key IN ({placeholders})"
            args.extend(eligible_scope_keys)
            ordering = (
                "json_array_length(assertions.scope_json, '$.all_of') DESC, "
                "assertions.updated_at DESC"
            )
            committed_ordering = (
                "json_array_length(governed_candidate.scope_json, '$.all_of') DESC, "
                "governed_candidate.updated_at DESC"
            )
            candidate_limit = bounded_scoped_candidate_limit(requested_limit)

        if committed_current_read:
            probe_base_query = query
            probe_base_args = tuple(args)
            committed_head = committed_situation_change_head_sql(
                target_kind="assertion",
                row_id_sql="governed_candidate.assertion_id",
                authority_ref_sql="governed_candidate.authority_ref",
            )
            normal_ranked_query = bounded_normal_candidates_sql(
                base_sql=query,
                normal_eligibility_sql=" AND ".join(committed_normal_clauses),
                ordering_sql=committed_ordering,
                partition_by_sql="governed_candidate.entity_id",
                result_ordering_sql="entity_id, governed_candidate_rank",
            )
            ranked_query = bounded_committed_candidates_sql(
                base_sql=query,
                committed_head_sql=committed_head,
                normal_eligibility_sql=" AND ".join(committed_normal_clauses),
                ordering_sql=committed_ordering,
                partition_by_sql="governed_candidate.entity_id",
                result_ordering_sql=(
                    "entity_id, governed_committed_head DESC, governed_candidate_rank"
                ),
            )
            args.extend((*committed_normal_args, candidate_limit))
        else:
            ranked_query = f"""
                WITH ranked_assertions AS (
                    SELECT candidates.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY candidates.entity_id
                               ORDER BY {ordering.replace("assertions.", "candidates.")}
                           ) AS governed_entity_rank
                    FROM ({query}) AS candidates
                )
                SELECT *
                FROM ranked_assertions
                WHERE governed_entity_rank <= ?
                ORDER BY entity_id, governed_entity_rank
            """
            args.append(candidate_limit)
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            if committed_current_read:
                assert normal_ranked_query is not None
                assert probe_base_query is not None
                assert probe_base_args is not None
                rows = await select_bounded_committed_candidates(
                    db,
                    target_kind="assertion",
                    identity_field="assertion_id",
                    probe_base_sql=probe_base_query,
                    probe_base_args=probe_base_args,
                    normal_sql=normal_ranked_query,
                    committed_sql=ranked_query,
                    args=tuple(args),
                )
            else:
                async with db.execute(ranked_query, tuple(args)) as cursor:
                    rows = await cursor.fetchall()

        candidates: Dict[str, List[Dict[str, Any]]] = {entity_id: [] for entity_id in unique_ids}
        for row in rows:
            assertion = assertion_row_to_dict(row)
            candidates[str(assertion["entity_id"])].append(assertion)

        result: Dict[str, List[Dict[str, Any]]] = {}
        for entity_id, assertions in candidates.items():
            assertions = [
                assertion
                for assertion in assertions
                if scope_matches(assertion.get("scope"), requested_scope)
            ]
            if committed_current_read:
                if not include_expired:
                    assertions = [
                        assertion
                        for assertion in assertions
                        if assertion.get("expires_at") is None
                        or float(assertion["expires_at"]) > at
                    ]
                if validation_states:
                    allowed_validation_states = {
                        str(item).strip() for item in validation_states
                    }
                    assertions = [
                        assertion
                        for assertion in assertions
                        if str(assertion.get("validation_state") or "")
                        in allowed_validation_states
                    ]
            assertions.sort(
                key=lambda assertion: (
                    scope_specificity(assertion.get("scope")),
                    float(assertion.get("updated_at") or 0.0),
                ),
                reverse=True,
            )
            if effective_range is not None:
                result[entity_id] = select_governed_range_rows(
                    assertions,
                    identity_field="assertion_id",
                    range_start=effective_range[0],
                    range_end=effective_range[1],
                    include_expired=include_expired,
                    limit=requested_limit,
                )
                continue
            current_by_slot: dict[str, Dict[str, Any]] = {}
            for assertion in assertions:
                slot = assertion["slot_key"] or "\x1f".join(
                    (
                        assertion["entity_type"],
                        assertion["entity_id"],
                        assertion["trait_name"],
                        assertion["target_entity_id"],
                    )
                )
                current_by_slot.setdefault(slot, assertion)
                if len(current_by_slot) >= requested_limit:
                    break
            result[entity_id] = list(current_by_slot.values())
        return result

    async def count_tom_assertions(
        self,
        *,
        entity_id: Optional[str] = None,
        entity_type: Optional[str] = None,
        trait_families: Optional[List[str]] = None,
        validation_states: Optional[List[str]] = None,
        include_expired: bool = True,
        include_inactive: bool = False,
        include_superseded: bool = False,
        target_entity_id: Optional[str] = None,
        temporal_clause: Optional[tuple[str, list[Any]]] = None,
        query: str | None = None,
        status_group: KnowledgeStatusGroup | None = None,
        pending_group: PendingAssertionScope | None = None,
        assertion_id: str | None = None,
    ) -> int:
        """Count ToM assertions with the same filters as list_tom_assertions."""
        await self._database.initialize()
        search_query = query
        sql = f"SELECT COUNT(*) FROM tom_trait_assertions WHERE {ASSERTION_FACT_SQL}"
        sql += _FORGOTTEN_ASSERTION_EXCLUSION_SQL
        args: list[Any] = []
        if entity_id:
            sql += " AND entity_id = ?"
            args.append(entity_id)
        if entity_type:
            sql += " AND entity_type = ?"
            args.append(entity_type)
        if trait_families:
            placeholders = ", ".join("?" for _ in trait_families)
            sql += f" AND trait_family IN ({placeholders})"
            args.extend([str(item).strip().lower() for item in trait_families])
        if validation_states:
            placeholders = ", ".join("?" for _ in validation_states)
            sql += f" AND validation_state IN ({placeholders})"
            args.extend([str(item).strip() for item in validation_states])
        if target_entity_id:
            sql += " AND target_entity_id = ?"
            args.append(target_entity_id)
        if not include_expired:
            now = time.time()
            sql += " AND (expires_at IS NULL OR expires_at > ?)"
            args.append(now)
        if not include_inactive:
            status_sql, status_args = _excluded_status_clause(include_superseded=include_superseded)
            sql += status_sql
            args.extend(status_args)
        if temporal_clause:
            tc_sql, tc_params = temporal_clause
            if tc_sql:
                sql += f" AND {tc_sql}"
                args.extend(tc_params)
        if assertion_id is not None:
            sql += " AND assertion_id = ?"
            args.append(assertion_id)
        if pending_group:
            pending_sql, pending_args = pending_assertion_clause(pending_group, time.time())
            sql += pending_sql
            args.extend(pending_args)
        group_sql, group_args = status_group_clause(ASSERTION_STATUS_GROUP_SQL, status_group)
        sql += group_sql
        args.extend(group_args)
        search_sql, search_args = _assertion_list_search_clause(search_query)
        sql += search_sql
        args.extend(search_args)
        async with sqlite_connection_async(self._database.db_path) as db:
            async with db.execute(sql, tuple(args)) as cursor:
                row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def list_tom_assertions(
        self,
        *,
        entity_id: Optional[str] = None,
        entity_type: Optional[str] = None,
        trait_families: Optional[List[str]] = None,
        validation_states: Optional[List[str]] = None,
        include_expired: bool = True,
        include_inactive: bool = False,
        include_superseded: bool = False,
        target_entity_id: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
        temporal_clause: Optional[tuple[str, list[Any]]] = None,
        query: str | None = None,
        status_group: KnowledgeStatusGroup | None = None,
        pending_group: PendingAssertionScope | None = None,
        assertion_id: str | None = None,
    ) -> List[Dict[str, Any]]:
        """List ToM assertions ordered by recency.

        By default non-current rows are excluded; pass ``include_superseded=True``
        for historical reads or ``include_inactive=True`` for admin/debug reads.
        """
        await self._database.initialize()
        search_query = query
        query = f"SELECT * FROM tom_trait_assertions WHERE {ASSERTION_FACT_SQL}"
        query += _FORGOTTEN_ASSERTION_EXCLUSION_SQL
        args: list[Any] = []
        if entity_id:
            query += " AND entity_id = ?"
            args.append(entity_id)
        if entity_type:
            query += " AND entity_type = ?"
            args.append(entity_type)
        if trait_families:
            placeholders = ", ".join("?" for _ in trait_families)
            query += f" AND trait_family IN ({placeholders})"
            args.extend([str(item).strip().lower() for item in trait_families])
        if validation_states:
            placeholders = ", ".join("?" for _ in validation_states)
            query += f" AND validation_state IN ({placeholders})"
            args.extend([str(item).strip() for item in validation_states])
        if target_entity_id:
            query += " AND target_entity_id = ?"
            args.append(target_entity_id)
        if not include_expired:
            now = time.time()
            query += " AND (expires_at IS NULL OR expires_at > ?)"
            args.append(now)
        if not include_inactive:
            status_sql, status_args = _excluded_status_clause(include_superseded=include_superseded)
            query += status_sql
            args.extend(status_args)
        if temporal_clause:
            tc_sql, tc_params = temporal_clause
            if tc_sql:
                query += f" AND {tc_sql}"
                args.extend(tc_params)
        if assertion_id is not None:
            query += " AND assertion_id = ?"
            args.append(assertion_id)
        if pending_group:
            pending_sql, pending_args = pending_assertion_clause(pending_group, time.time())
            query += pending_sql
            args.extend(pending_args)
        group_sql, group_args = status_group_clause(ASSERTION_STATUS_GROUP_SQL, status_group)
        query += group_sql
        args.extend(group_args)
        search_sql, search_args = _assertion_list_search_clause(search_query)
        query += search_sql
        args.extend(search_args)
        query += " ORDER BY updated_at DESC, assertion_id ASC LIMIT ? OFFSET ?"
        args.append(int(limit))
        args.append(int(offset))

        rows = await fetch_sqlite_rows(self._database.db_path, query, args)
        return [assertion_row_to_dict(row) for row in rows]

    async def list_assertions_for_episode(
        self,
        *,
        episode_id: str,
        limit: int = 100,
        event_limit: int = 500,
    ) -> List[Dict[str, Any]]:
        """List live assertions inferred from events in an episode.

        The link is derived, not stored: an assertion belongs to an episode when
        its ``evidence_events`` JSON array overlaps the episode's membership
        rows. Keep the event-id set bounded so this query stays a detail-page
        lookup instead of becoming an unbounded scan.
        """
        await self._database.initialize()

        async with sqlite_connection_async(self._database.db_path) as db:
            async with db.execute(
                """
                SELECT event_id
                FROM episode_events
                WHERE episode_id = ?
                ORDER BY added_at ASC
                LIMIT ?
                """,
                (episode_id, int(event_limit)),
            ) as cursor:
                event_rows = await cursor.fetchall()

        event_ids = [str(row[0]) for row in event_rows if row and row[0]]
        if not event_ids:
            return []

        event_placeholders = ", ".join("?" for _ in event_ids)
        status_sql, status_args = _excluded_status_clause()
        query = f"""
            SELECT DISTINCT a.*
            FROM tom_trait_assertions AS a
            JOIN json_each(a.evidence_events) AS evidence
              ON evidence.value IN ({event_placeholders})
            WHERE {ASSERTION_FACT_SQL}
            {status_sql}
            ORDER BY a.updated_at DESC
            LIMIT ?
        """
        args: list[Any] = [*event_ids, *status_args, int(limit)]

        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query, tuple(args)) as cursor:
                rows = await cursor.fetchall()
        return [assertion_row_to_dict(row) for row in rows]

    async def expire_session_decay_assertions(
        self,
        *,
        entity_ids: List[str],
    ) -> int:
        """Mark tentative session-decay assertions as expired for the given entities."""
        if not entity_ids:
            return 0
        await self._database.initialize()
        now = time.time()
        placeholders = ", ".join("?" for _ in entity_ids)
        async with sqlite_connection_async(self._database.db_path) as db:
            cursor = await db.execute(
                f"""
                UPDATE tom_trait_assertions
                SET validation_state = 'expired', status = 'expired',
                    expires_at = ?, updated_at = ?
                WHERE entity_id IN ({placeholders})
                  AND decay_policy = 'session_decay'
                  AND validation_state = 'tentative'
                """,
                (now, now, *entity_ids),
            )
            count = int(cursor.rowcount)
            await db.commit()
        return count

    async def list_assertions_by_status(
        self,
        status: str,
        *,
        entity_id: Optional[str] = None,
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        """Return all assertion rows with the given ``status`` value.

        This is a low-level admin/maintenance query that bypasses the normal
        ``RETRIEVAL_EXCLUDED_STATUSES`` filter intentionally — for example, to
        fetch ``status='shadow'`` rows that the normal read path hides.
        """
        await self._database.initialize()
        query = "SELECT * FROM tom_trait_assertions WHERE status = ?"
        args: list[Any] = [status]
        if entity_id:
            query += " AND entity_id = ?"
            args.append(entity_id)
        query += " ORDER BY updated_at DESC LIMIT ?"
        args.append(int(limit))
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query, tuple(args)) as cursor:
                rows = await cursor.fetchall()
        return [assertion_row_to_dict(row) for row in rows]

    async def get_tom_assertion(self, *, assertion_id: str) -> Optional[Dict[str, Any]]:
        """Fetch one ToM assertion by id."""
        await self._database.initialize()
        async with aiosqlite.connect(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM tom_trait_assertions WHERE assertion_id = ?",
                (assertion_id,),
            ) as cursor:
                row = await cursor.fetchone()
        return assertion_row_to_dict(row) if row else None

    async def batch_list_tom_assertions(
        self,
        *,
        entity_ids: List[str],
        entity_type: Optional[str] = None,
        trait_families: Optional[List[str]] = None,
        validation_states: Optional[List[str]] = None,
        include_expired: bool = False,
        include_inactive: bool = False,
        include_superseded: bool = False,
        target_entity_id: Optional[str] = None,
        limit_per_entity: int = 100,
        temporal_clause: Optional[tuple[str, list[Any]]] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Batch-fetch assertions for multiple entities in one query.

        Non-current rows are excluded by default; pass ``include_superseded=True``
        for historical reads or ``include_inactive=True`` for admin/debug reads.
        """
        await self._database.initialize()
        if not entity_ids:
            return {}

        unique_ids = list(dict.fromkeys(entity_ids))
        id_placeholders = ", ".join("?" for _ in unique_ids)
        query = f"SELECT * FROM tom_trait_assertions WHERE {ASSERTION_FACT_SQL} AND entity_id IN ({id_placeholders})"
        query += _FORGOTTEN_ASSERTION_EXCLUSION_SQL
        args: list[Any] = list(unique_ids)

        if entity_type:
            query += " AND entity_type = ?"
            args.append(entity_type)
        if trait_families:
            tf_ph = ", ".join("?" for _ in trait_families)
            query += f" AND trait_family IN ({tf_ph})"
            args.extend(str(tf).strip().lower() for tf in trait_families)
        if validation_states:
            vs_ph = ", ".join("?" for _ in validation_states)
            query += f" AND validation_state IN ({vs_ph})"
            args.extend(str(vs).strip() for vs in validation_states)
        if target_entity_id:
            query += " AND target_entity_id = ?"
            args.append(target_entity_id)
        if not include_expired:
            now = time.time()
            query += " AND (expires_at IS NULL OR expires_at > ?)"
            args.append(now)
        if not include_inactive:
            status_sql, status_args = _excluded_status_clause(include_superseded=include_superseded)
            query += status_sql
            args.extend(status_args)
        if temporal_clause:
            tc_sql, tc_params = temporal_clause
            if tc_sql:
                query += f" AND {tc_sql}"
                args.extend(tc_params)
        query += " ORDER BY updated_at DESC"

        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query, tuple(args)) as cursor:
                rows = await cursor.fetchall()

        result: Dict[str, List[Dict[str, Any]]] = {eid: [] for eid in unique_ids}
        for row in rows:
            assertion = assertion_row_to_dict(row)
            eid = assertion["entity_id"]
            if eid in result and len(result[eid]) < limit_per_entity:
                result[eid].append(assertion)
        return result

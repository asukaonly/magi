"""Clear user-owned data in the shared memory database."""

from __future__ import annotations

from dataclasses import dataclass

import aiosqlite

from ..core.sqlite import sqlite_connection_async
from .clear_generation import advance_memory_clear_generation
from .context_scope.cache_epoch import invalidate_context_caches
from .context_scope.catalog import clear_user_contexts
from .l2.store import L2_USER_CONTENT_TABLES

_L2_ENTITY_USER_TABLES = (
    "entity_identity_reviews",
    "entity_identity_tombstones",
    "entity_source_bindings",
    "entity_identity_redirects",
    "entity_identity_evidence",
    "entity_identity_operations",
    "entity_name_evidence",
    "entity_mentions",
    "entity_aliases",
    "entity_catalog",
)

_L3_USER_TABLES = (
    "summary_event_links",
    "summary_task_links",
    "l3_summary_chunks",
    "l3_summaries_fts",
    "daily_mood_aggregate",
    "summaries",
)

_L4_USER_TABLES = (
    "l4_skill_event_links",
    "l4_skill_chunks",
    "l4_execution_traces",
    "l4_skills_fts",
    "procedural_skills",
    "l4_task_defaults",
)

_SHARED_AUXILIARY_USER_TABLES = (
    "timeline_album_inputs",
    "timeline_album_editions",
    "timeline_keeps",
    "timeline_reflections",
    "timeline_seal_members",
    "timeline_seals",
    "chat_turn_links",
    "post_turn_effect_receipts",
    "l0_outcome_receipts",
    "memory_retention_scan_cursors",
    # Full-memory clear owns dormant L0 rows as well. The optional L0 store
    # cannot be relied on to exist when a user clears memory.
    "l0_attention_items",
    "l0_sessions",
    # Retired L0 tables are included for upgraded or interrupted installations.
    "l0_goal_stack",
    "l0_active_entities",
    "l0_temporary_tactics",
    "l0_forgotten_tactic_source_refs",
    "l0_forgotten_attention_source_refs",
    "l0_forgotten_attention_entities",
    "memory_source_turn_cutoffs",
    "memory_time_range_forget_barriers",
    "memory_forget_operation_refs",
    "memory_pending_source_redactions",
    "memory_forget_operation_events",
    "memory_forget_operations",
    "embedding_rebuild_job_layers",
    "embedding_rebuild_jobs",
    "history_import_job_records",
    "history_import_source_records",
    "history_import_jobs",
    "manual_entries",
    "timeline_cover_preferences",
    "pending_image_uploads",
    # Earlier owner deletions can enqueue additional releases during a clear.
    "experience_cover_reclaims",
    "place_labels",
    "place_geocode_cache",
    "location_samples",
)


@dataclass(frozen=True, slots=True)
class SharedMemoryClearCounts:
    """Counts removed from layers that may not be active in this runtime."""

    l0: int = 0
    l2: int = 0
    l3: int = 0
    l4: int = 0


async def _count_existing_rows(
    db: aiosqlite.Connection,
    existing_tables: set[str],
    tables: tuple[str, ...],
) -> int:
    total = 0
    for table in tables:
        if table not in existing_tables:
            continue
        async with db.execute(f"SELECT COUNT(*) FROM {table}") as cursor:
            row = await cursor.fetchone()
        total += int(row[0]) if row else 0
    return total


async def clear_shared_structured_memory(
    db_path: str,
    *,
    advance_clear_generation: bool = False,
) -> SharedMemoryClearCounts:
    """Delete structured shared memory; vector lifecycle belongs to its factory."""

    counts = SharedMemoryClearCounts()
    async with sqlite_connection_async(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            if advance_clear_generation:
                await advance_memory_clear_generation(db)
            async with db.execute("SELECT name FROM sqlite_master WHERE type = 'table'") as cursor:
                existing_tables = {str(row[0]) for row in await cursor.fetchall()}
            counts = SharedMemoryClearCounts(
                l0=await _count_existing_rows(
                    db,
                    existing_tables,
                    ("l0_attention_items", "l0_sessions"),
                ),
                l2=await _count_existing_rows(
                    db,
                    existing_tables,
                    ("tom_trait_assertions", "entity_catalog", "entity_mentions"),
                ),
                l3=await _count_existing_rows(db, existing_tables, ("summaries",)),
                l4=await _count_existing_rows(db, existing_tables, ("procedural_skills",)),
            )
            if {
                "memory_context_catalog",
                "memory_context_aliases",
                "memory_context_bindings",
            }.issubset(existing_tables):
                await clear_user_contexts(db)
            for table in (
                *L2_USER_CONTENT_TABLES,
                *_L2_ENTITY_USER_TABLES,
                *_L3_USER_TABLES,
                *_L4_USER_TABLES,
                *_SHARED_AUXILIARY_USER_TABLES,
            ):
                if table in existing_tables:
                    await db.execute(f"DELETE FROM {table}")
            await db.commit()
            invalidate_context_caches(db_path)
        except Exception:
            await db.rollback()
            raise
    return counts


__all__ = ["SharedMemoryClearCounts", "clear_shared_structured_memory"]

"""Idempotent cross-layer cleanup for persisted source references."""

from __future__ import annotations

import asyncio

import json
import time
from pathlib import Path
from typing import Any

from ...core.sqlite import sqlite_connection_async
from ..l2.store import L2CognitionStore
from ..l3.daily_mood.store import DailyMoodAggregateStore
from ..source_event_governance import (
    normalize_source_event_ids,
    plugin_object_identity,
    plugin_revision_identity,
)

_ARCHIVE_REFERENCE_PAGE_SIZE = 500
_PROJECTION_REFERENCE_PAGE_SIZE = 500


class ForgetLayerCleanup:
    """Invoke each layer after durable barriers have already been committed."""

    def __init__(self, host: Any) -> None:
        self._host = host
        self._paused_governance: L2CognitionStore | None = None

    def _governance_store(self) -> L2CognitionStore:
        """Keep the same transactional withdrawal rules when processing is paused."""
        host = self._host
        active: L2CognitionStore | None = host.l2
        if active is not None:
            return active
        if self._paused_governance is None:
            self._paused_governance = L2CognitionStore(
                db_path=host.memory_db_path,
                evidence_record_resolver=host.l1.get_evidence_records if host.l1 else None,
                evidence_timestamp_resolver=host.l1.get_event_timestamps if host.l1 else None,
            )
        return self._paused_governance

    async def cleanup_references(
        self,
        references: tuple[str, ...] | list[str],
        *,
        reason: str,
        retain_l2_replay_barriers: bool = True,
        prepared_entity_ids: tuple[str, ...] = (),
        entity_refresh_started_at: float | None = None,
        temporal_turn_references: tuple[str, ...] = (),
    ) -> None:
        normalized = normalize_source_event_ids(references)
        if not normalized:
            return
        host = self._host
        refresh_started_at = float(entity_refresh_started_at or time.time())

        cleanup_external = getattr(host, "external_derivation_cleanup", None)
        if cleanup_external is not None:
            await cleanup_external(list(normalized))

        await self._governance_store().forget_source_events(
            normalized,
            reason=reason,
            persist_barrier=False,
            retain_replay_barriers=retain_l2_replay_barriers,
        )
        pipeline = getattr(host, "l2_pipeline", None)
        if pipeline is not None:
            await pipeline.links.drain_event_entity_link_outbox(raise_on_error=True)
        references_store = getattr(host, "asset_references", None)
        if references_store is not None:
            await references_store.reclaim_displaced_images()
        await DailyMoodAggregateStore(host.memory_db_path).forget_source_events(normalized)
        if host.l2_entity_catalog is not None:
            await host.l2_entity_catalog.finish_source_event_forgetting(
                prepared_entity_ids,
                updated_after=refresh_started_at,
            )
        if host.l3 is not None:
            await host.l3.forget_source_events(list(normalized))
        if host.l0 is not None:
            turn_cutoff_ids = set(normalize_source_event_ids(temporal_turn_references))
            remove_temporal = getattr(
                host.l0,
                "remove_attention_for_turn_cutoffs",
                None,
            )
            if turn_cutoff_ids and callable(remove_temporal):
                await remove_temporal(turn_cutoff_ids)
            permanent_references = tuple(
                reference for reference in normalized if reference not in turn_cutoff_ids
            )
            if permanent_references:
                await host.l0.forget_attention_items(permanent_references)
        if host.l4 is not None:
            await host.l4.forget_source_events(
                normalized,
                reason=reason,
                persist_barrier=False,
            )

    async def discard_source_copies(self, selector_kind: str, event_ids: list[str]) -> None:
        """Purge source originals after governance and before checkpointing this page."""
        cleanup = getattr(self._host, "external_source_cleanup", None)
        l1 = self._host.l1
        identities = await l1.get_raw_event_source_identities(event_ids) if l1 is not None else {}
        if cleanup is not None:
            revision_keys = {
                str(identity["idempotency_key"]) for identity in identities.values()
                if plugin_revision_identity(identity.get("idempotency_key"))
            }
            await cleanup(event_ids, revision_keys)
        if l1 is None:
            return
        # History imports and chat have their own retirement protocols. Plugin
        # originals can be purged because their barriers outlive the L1 row.
        selected = [
            event_id for event_id, identity in identities.items()
            if selector_kind == "source_records" or plugin_object_identity(identity.get("source_item_id"))
        ]
        if selected and await l1.purge_deleted_events(selected) != len(selected):
            raise RuntimeError("Source cleanup could not retire all selected originals")

    async def cleanup_operation_archives(self, operation_id: str) -> dict[str, int]:
        """Remove every archived row governed by one durable forget operation."""
        host = self._host
        return await _forget_operation_archives(
            getattr(host, "_archive_dir", None),
            memory_db_path=host.memory_db_path,
            operation_id=operation_id,
        )

    async def cleanup_entity_projection_sources(
        self,
        operation_id: str,
        *,
        reason: str,
    ) -> dict[str, int]:
        """Remove L3/L4 derivatives built from the deleted entity's old evidence."""
        removed = {"l3_summaries": 0, "l4_skills": 0}
        after_event_id = ""
        while True:
            async with sqlite_connection_async(self._host.memory_db_path) as db:
                async with db.execute(
                    """
                    SELECT DISTINCT event_id
                    FROM memory_projection_blocks
                    WHERE operation_id = ? AND block_kind = 'entity_projection'
                      AND event_id > ?
                    ORDER BY event_id
                    LIMIT ?
                    """,
                    (
                        str(operation_id),
                        after_event_id,
                        _PROJECTION_REFERENCE_PAGE_SIZE,
                    ),
                ) as cursor:
                    event_ids = tuple(str(row[0]) for row in await cursor.fetchall())
            if not event_ids:
                return removed
            cleanup_external = getattr(self._host, "external_derivation_cleanup", None)
            if cleanup_external is not None:
                await cleanup_external(list(event_ids))
            if self._host.l3 is not None:
                removed["l3_summaries"] += int(
                    await self._host.l3.forget_source_events(list(event_ids))
                )
            if self._host.l4 is not None:
                removed["l4_skills"] += int(
                    await self._host.l4.forget_source_events(
                        event_ids,
                        reason=reason,
                        persist_barrier=False,
                    )
                )
            after_event_id = event_ids[-1]


async def _forget_operation_archives(
    archive_dir: Path | str | None,
    *,
    memory_db_path: Path | str,
    operation_id: str,
) -> dict[str, int]:
    """Remove archived rows once per archive database for one operation."""
    removed = {"archived_l1_events": 0, "archived_l3_summaries": 0}
    if archive_dir is None:
        return removed
    root = Path(archive_dir)
    normalized_operation_id = str(operation_id or "").strip()
    if not normalized_operation_id:
        return removed

    archive_paths = await asyncio.to_thread(lambda: sorted(root.glob("*.db")))
    if not archive_paths:
        return removed

    async with sqlite_connection_async(memory_db_path) as source_db:
        first_l1_page = await _operation_l1_reference_page(
            source_db,
            operation_id=normalized_operation_id,
            after_reference="",
        )
        first_derivative_page = await _operation_derivative_reference_page(
            source_db,
            operation_id=normalized_operation_id,
            after_reference="",
        )
        if not first_l1_page and not first_derivative_page:
            return removed

        for archive_path in archive_paths:
            async with sqlite_connection_async(archive_path) as archive_db:
                await archive_db.execute("BEGIN IMMEDIATE")
                try:
                    async with archive_db.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ) as cursor:
                        tables = {str(row[0]) for row in await cursor.fetchall()}

                    l1_references = first_l1_page
                    while l1_references:
                        references_json = json.dumps(
                            l1_references,
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                        if "archived_l1_events" in tables:
                            cursor = await archive_db.execute(
                                """
                                DELETE FROM archived_l1_events
                                WHERE event_id IN (
                                    SELECT CAST(value AS TEXT) FROM json_each(?)
                                )
                                """,
                                (references_json,),
                            )
                            removed["archived_l1_events"] += max(
                                int(cursor.rowcount or 0),
                                0,
                            )

                        l1_references = await _operation_l1_reference_page(
                            source_db,
                            operation_id=normalized_operation_id,
                            after_reference=l1_references[-1],
                        )

                    derivative_references = first_derivative_page
                    while derivative_references:
                        references_json = json.dumps(
                            derivative_references,
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                        if "archived_l3_summaries" in tables:
                            cursor = await archive_db.execute(
                                """
                                DELETE FROM archived_l3_summaries
                                WHERE EXISTS (
                                    SELECT 1
                                    FROM json_each(
                                        CASE
                                            WHEN json_valid(payload_json)
                                                THEN payload_json
                                            ELSE '{}'
                                        END,
                                        '$.summary.source_event_ids'
                                    ) AS source
                                    WHERE CAST(source.value AS TEXT) IN (
                                        SELECT CAST(value AS TEXT) FROM json_each(?)
                                    )
                                ) OR EXISTS (
                                    SELECT 1
                                    FROM json_each(
                                        CASE
                                            WHEN json_valid(payload_json)
                                                THEN payload_json
                                            ELSE '{}'
                                        END,
                                        '$.event_links'
                                    ) AS link
                                    WHERE CAST(
                                        json_extract(
                                            CASE
                                                WHEN json_valid(link.value)
                                                    THEN link.value
                                                ELSE '{}'
                                            END,
                                            '$.event_id'
                                        ) AS TEXT
                                    )
                                        IN (
                                            SELECT CAST(value AS TEXT) FROM json_each(?)
                                        )
                                )
                                """,
                                (references_json, references_json),
                            )
                            removed["archived_l3_summaries"] += max(
                                int(cursor.rowcount or 0),
                                0,
                            )

                        derivative_references = await _operation_derivative_reference_page(
                            source_db,
                            operation_id=normalized_operation_id,
                            after_reference=derivative_references[-1],
                        )
                    await archive_db.commit()
                except BaseException:
                    await archive_db.rollback()
                    raise
    return removed


async def _operation_l1_reference_page(
    db: Any,
    *,
    operation_id: str,
    after_reference: str,
) -> tuple[str, ...]:
    """Read raw events that this operation is authorized to delete from L1."""
    async with db.execute(
        """
        SELECT source_ref
        FROM (
            SELECT event_id AS source_ref
            FROM memory_forget_operation_events
            WHERE operation_id = ?
            UNION
            SELECT source_ref
            FROM memory_forget_operation_refs
            WHERE operation_id = ? AND ref_type = 'audit_event'
        )
        WHERE source_ref > ?
        ORDER BY source_ref
        LIMIT ?
        """,
        (
            operation_id,
            operation_id,
            str(after_reference),
            _ARCHIVE_REFERENCE_PAGE_SIZE,
        ),
    ) as cursor:
        return normalize_source_event_ids(str(row[0]) for row in await cursor.fetchall())


async def _operation_derivative_reference_page(
    db: Any,
    *,
    operation_id: str,
    after_reference: str,
) -> tuple[str, ...]:
    """Read one stable page of references governing derived archive rows."""
    async with db.execute(
        """
        SELECT source_ref
        FROM (
            SELECT source_ref
            FROM memory_forget_operation_refs
            WHERE operation_id = ? AND ref_role IN ('barrier', 'cleanup')
            UNION
            SELECT event_id AS source_ref
            FROM memory_forget_operation_events
            WHERE operation_id = ?
            UNION
            SELECT event_id AS source_ref
            FROM memory_projection_blocks
            WHERE operation_id = ?
              AND block_kind != 'entity_projection_candidate'
        )
        WHERE source_ref > ?
        ORDER BY source_ref
        LIMIT ?
        """,
        (
            operation_id,
            operation_id,
            operation_id,
            str(after_reference),
            _ARCHIVE_REFERENCE_PAGE_SIZE,
        ),
    ) as cursor:
        return normalize_source_event_ids(str(row[0]) for row in await cursor.fetchall())


__all__ = ["ForgetLayerCleanup"]

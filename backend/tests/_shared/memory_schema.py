"""Shared schema setup for memory tests.

Single source of truth for the memory_shared release baseline, used by
tests/memory/l2/conftest.py, tests/memory/l3/conftest.py, and
tests/api/conftest.py.
"""

from __future__ import annotations

import asyncio
import importlib.util
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType

import aiosqlite

_MIGRATIONS_DIR = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "magi"
    / "db"
    / "migrations"
    / "memory_shared"
    / "versions"
)

MEMORY_SHARED_MIGRATIONS: tuple[str, ...] = (
    "v1_initial.py",
    "v2_experience_drafts.py",
    "v3_experience_draft_cover.py",
    "v4_memory_corrections.py",
    "v5_assertion_scope_uniqueness.py",
    "v6_relationship_governance_slots.py",
    "v7_l3_derivation_state.py",
    "v9_memory_clear_generation.py",
    "v10_relationship_version_snapshot.py",
    "v11_correction_evidence_governance.py",
    "v12_scheduled_correction_transitions.py",
    "v13_stable_context_scopes.py",
    "v14_relationship_conflict_effects.py",
    "v15_correction_evidence_fail_closed.py",
    "v16_relationship_correction_reconciliation.py",
    "v17_scheduled_correction_cancellation.py",
    "v18_persistent_forget_governance.py",
    "v19_claim_evidence_ledger.py",
    "v20_identity_rekey_indexes.py",
    "v21_source_event_forgetting.py",
    "v22_l4_source_event_links.py",
    "v23_l0_tactic_source_tombstones.py",
    "v24_entity_name_evidence.py",
    "v25_daily_mood_source_events.py",
    "v26_manual_entry_projection_intent.py",
    "v27_durable_forget_operations.py",
    "v28_time_range_forget_barriers.py",
    "v29_correction_revert_blocks.py",
    "v30_correction_request_fingerprints.py",
    "v31_correction_replacement_slot_index.py",
    "v32_forget_source_owner_refs.py",
    "v33_chat_forget_activation.py",
    "v35_l0_attention_state.py",
    "v36_history_imports.py",
    "v37_history_import_selection.py",
    "v38_l2_grounded_claims.py",
    "v39_l2_projection_leases.py",
    "v40_l2_entity_link_outbox.py",
    "v41_l2_claim_subject_revisions.py",
    "v42_l2_projection_batch_descriptors.py",
    "v43_assertion_semantic_lineage.py",
    "v44_l2_pending_reviews.py",
    "v45_profile_projection_highwaters.py",
    "v46_history_import_adapters.py",
    "v47_history_import_deletion_privacy.py",
    "v48_history_import_l2_reimport.py",
    "v49_l4_strategy_revisions.py",
    "v50_profile_fact_descriptions.py",
    "v51_portrait_prompt_contract.py",
    "v52_entity_identity_governance.py",
    "v54_preference_exclusions.py",
    "v55_retention_scan_cursors.py",
    "v56_l0_outcome_receipts.py",
    "v57_entity_identity_tombstones.py",
    "v58_history_import_source_roles.py",
    "v59_timeline_cover_preferences.py",
    "v60_vector_projection_journal.py",
    "v61_source_records_forget_selector.py",
    "v62_graph_source_evidence.py",
    "v63_assertion_source_evidence.py",
    "v64_maintenance_indexes.py",
    "v65_catalog_name_revision.py",
    "v66_promotion_counter.py",
    "v67_source_redactions.py",
    "v68_experience_curation.py",
    "v69_timeline_organization.py",
    "v70_chapter_restore.py",
    "v71_detached_drafts.py",
    "v72_managed_images.py",
    "v73_search_visibility.py",
    "v74_history_relations.py",
    "v75_chat_changes.py",
    "v76_chat_followup.py",
    "v77_entity_index.py",
    "v78_chat_turn_links.py",
    "v79_identity_evidence.py",
    "v80_task_defaults.py",
    "v81_l4_attempts.py",
    "v82_task_scope.py",
    "v83_diary_evidence.py",
    "v84_diary_note_guard.py",
    "v85_timeline_keeps.py",
    "v86_timeline_reflections.py",
    "v87_timeline_seals.py",
    "v88_sealed_turn_members.py",
    "v89_album_editions.py",
)


def _load_migration(filename: str) -> ModuleType:
    migration_path = _MIGRATIONS_DIR / filename
    spec = importlib.util.spec_from_file_location(f"memory_shared_{filename}", migration_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load migration {migration_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _migration_sql(filename: str) -> str:
    migration = _load_migration(filename)
    fresh_schema = getattr(migration, "schema_sql_for_fresh_database", None)
    return fresh_schema() if fresh_schema is not None else migration.SCHEMA_SQL


@contextmanager
def _publish_new_database(path: Path) -> Iterator[Path]:
    """Only publish on success, without replacing a concurrent creator's file."""
    with TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        yield staged
        # Keep publication atomic with no cancellation point before cleanup.
        path.hardlink_to(staged)


async def apply_memory_shared_schema(db_path: str) -> None:
    """Build each new test database in memory and publish one completed backup."""
    path = Path(db_path)
    special = not db_path or str(db_path) == ":memory:" or str(db_path).startswith("file:")
    if special or await asyncio.to_thread(path.exists):
        for filename in MEMORY_SHARED_MIGRATIONS:
            async with aiosqlite.connect(db_path) as db:
                await db.executescript(_migration_sql(filename))
        return

    with _publish_new_database(path) as staged:
        # Backup runs on the source worker. Drain it before closing the target on cancellation.
        async with aiosqlite.connect(staged) as target, aiosqlite.connect(":memory:") as source:
            for filename in MEMORY_SHARED_MIGRATIONS:
                await source.executescript(_migration_sql(filename))
            await source.commit()
            await source.backup(target)

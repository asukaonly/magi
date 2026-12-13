"""Relationship source candidates on upgraded and continuously updated memory stores."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import aiosqlite
import pytest
from alembic import command
from sqlalchemy.exc import IntegrityError

from magi.db.runner import (
    MIGRATION_TARGETS,
    MigrationExecutionError,
    _build_config,
    run_upgrade_database,
)
from magi.memory.l2.corrections.forget_governance import (
    ClaimGovernanceIdentityRewrite,
    rewrite_claim_governance_identities,
)
from magi.memory.l2.corrections.models import CorrectionTargetKind
from magi.memory.l2.graph.source_event_claims import (
    _CURRENT_CLAIMS,
    _HISTORICAL_CLAIMS,
    relationship_claims_for_events,
)


def _edge(db: sqlite3.Connection, key: str, fingerprint: str, evidence: list[str]) -> None:
    db.execute(
        """
        INSERT INTO knowledge_graph(triple_id, subject_id, subject_type, predicate, object_id,
            object_type, evidence_event_ids, first_observed_at, last_observed_at, created_at,
            updated_at, claim_fingerprint)
        VALUES (?, 'user:self', 'user', 'uses', ?, 'item', ?, 1, 2, 1, 2, ?)
    """,
        (key, key, json.dumps(evidence), fingerprint),
    )


def _version(
    db: sqlite3.Connection,
    key: str,
    fingerprint: str,
    evidence: list[str],
    *,
    triple_id: str = "historical-edge",
    governed: int = 1,
) -> None:
    db.execute(
        """
        INSERT INTO knowledge_graph_versions(version_id, triple_id, slot_key, claim_fingerprint,
            subject_id, subject_type, predicate, object_id, object_type, fact_kind, confidence,
            evidence_event_ids, status, created_at, governance_complete)
        VALUES (?, ?, 'slot', ?, 'user:self', 'user', 'uses', ?, 'item',
            'explicit_fact', .7, ?, 'active', 1, ?)
    """,
        (key, triple_id, fingerprint, key, json.dumps(evidence), governed),
    )


def _ledger(db: sqlite3.Connection, fingerprint: str, event_id: str) -> None:
    db.execute(
        """
        INSERT INTO memory_claim_evidence_events(target_kind, claim_fingerprint, event_id,
            observed_at, observed_from, observed_to, created_at)
        VALUES ('edge', ?, ?, 2, 1, 2, 2)
    """,
        (fingerprint, event_id),
    )


def _raw_versions(db: sqlite3.Connection) -> list[tuple[str, str]]:
    return db.execute("""
        SELECT version_id, event_id FROM knowledge_graph_versions_untracked_evidence
        ORDER BY version_id, event_id
    """).fetchall()


def test_failed_backfill_rolls_back_and_downgrade_protects_withdrawals(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    previous = "v61_source_records_forget_selector"
    run_upgrade_database("memory_shared", path, revision=previous)
    with sqlite3.connect(path) as db:
        _ledger(db, "claim", "event")
        db.execute("""
            INSERT INTO memory_forget_claim_rules(rule_id, target_kind, claim_fingerprint,
                semantic_fingerprint, forget_kind, created_at)
            VALUES ('r', 'edge', 'claim', 'semantic', 'event', 1)
        """)
        db.execute("INSERT INTO memory_forget_evidence_events VALUES ('r','event',2)")
        db.execute("""
            CREATE TRIGGER fail_withdrawal BEFORE UPDATE ON memory_claim_evidence_events
            BEGIN SELECT RAISE(ABORT, 'failed backfill'); END
        """)
    with pytest.raises(MigrationExecutionError) as failed:
        run_upgrade_database("memory_shared", path)
    assert isinstance(failed.value.__cause__, IntegrityError)
    assert "failed backfill" in str(failed.value.__cause__)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (previous,)
        assert "support_withdrawn_at" not in {
            r[1] for r in db.execute("PRAGMA table_info(memory_claim_evidence_events)")
        }
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'knowledge_graph_untracked_evidence'"
        ).fetchall()
        db.execute("DROP TRIGGER fail_withdrawal")
    run_upgrade_database("memory_shared", path)
    target = next(item for item in MIGRATION_TARGETS if item.name == "memory_shared")
    cfg = _build_config(target, path)
    with pytest.raises(RuntimeError, match="retained relationship evidence withdrawals"):
        command.downgrade(cfg, previous)
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT support_withdrawn_at FROM memory_claim_evidence_events"
        ).fetchone() == (2.0,)
        db.execute("DELETE FROM memory_claim_evidence_events")
    command.downgrade(cfg, previous)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (previous,)
        assert "support_withdrawn_at" not in {
            r[1] for r in db.execute("PRAGMA table_info(memory_claim_evidence_events)")
        }


@pytest.mark.asyncio
async def test_upgrade_indexes_all_three_source_paths_and_backfills_proven_withdrawals(
    tmp_path: Path,
) -> None:
    path = tmp_path / "memory.db"
    run_upgrade_database("memory_shared", path, revision="v61_source_records_forget_selector")
    with sqlite3.connect(path) as db:
        _ledger(db, "ledger", "target")
        _ledger(db, "independent", "target")
        _ledger(db, "ledger", "tombstone-only")
        _ledger(db, "range", "inside-unapplied")
        _ledger(db, "range", "range-applied")
        _edge(db, "ledger-current", "ledger", [])
        _edge(db, "without-fingerprint", "", ["target", "target"])
        _edge(db, "raw-current", "raw", ["target"])
        _edge(db, "authority", "authority", [])
        _version(db, "ledger-old", "ledger", [])
        _version(db, "no-fingerprint-old", "", ["target"])
        _version(db, "same-fingerprint-other-period", "raw", ["other"])
        _version(db, "ignored-old", "ledger", ["target"], governed=0)
        _version(db, "authority-old", "authority", [])
        _edge(db, "malformed", "malformed", [])
        db.execute(
            "UPDATE knowledge_graph SET evidence_event_ids = 'broken' WHERE triple_id = 'malformed'"
        )
        db.execute("""
            INSERT INTO memory_corrections(correction_id, request_id, actor_id, target_kind,
                target_id, slot_key, claim_fingerprint, correction_kind, before_json,
                source_event_id, created_at)
            VALUES ('c', 'req', 'user:self', 'edge', 'authority', 'slot', 'authority',
                'record_error', '{}', 'target', 1)
        """)
        db.execute(
            "UPDATE knowledge_graph SET authority_ref = 'correction:c' WHERE triple_id = 'authority'"
        )
        db.execute(
            "UPDATE knowledge_graph_versions SET correction_id = 'c' WHERE version_id = 'authority-old'"
        )
        db.execute("""
            INSERT INTO memory_forget_claim_rules(rule_id, target_kind, claim_fingerprint,
                semantic_fingerprint, forget_kind, created_at)
            VALUES ('r', 'edge', 'ledger', 'semantic', 'event', 3)
        """)
        db.execute(
            "INSERT INTO memory_forget_evidence_events(rule_id,event_id,created_at) VALUES ('r','target',4)"
        )
        db.execute("""
            INSERT INTO memory_forget_claim_rules(rule_id, target_kind, claim_fingerprint,
                semantic_fingerprint, forget_kind, effective_from, effective_to, created_at)
            VALUES ('range-rule', 'edge', 'range', 'semantic', 'time_range', 0, 10, 3)
        """)
        db.execute("""
            INSERT INTO memory_forget_evidence_events(rule_id, event_id, created_at)
            VALUES ('range-rule', 'range-applied', 5)
        """)
        db.execute("""
            INSERT INTO memory_source_event_tombstones(event_id,reason,created_at)
            VALUES ('tombstone-only','early barrier',3)
        """)

    # Interrupt v62 before its revision is recorded. Later, independent schema
    # cutovers have not run at this point and must never be replayed as v62.
    run_upgrade_database("memory_shared", path, revision="v62_graph_source_evidence")
    with sqlite3.connect(path) as db:
        db.execute("UPDATE alembic_version SET version_num = 'v61_source_records_forget_selector'")
    run_upgrade_database("memory_shared", path)
    with sqlite3.connect(path) as db:
        assert (
            db.execute("""
            SELECT claim_fingerprint, event_id, support_withdrawn_at FROM memory_claim_evidence_events
            ORDER BY claim_fingerprint, event_id
        """).fetchall()
            == [
                ("independent", "target", None),
                ("ledger", "target", 4.0),
                ("ledger", "tombstone-only", None),
                ("range", "inside-unapplied", None),
                ("range", "range-applied", 5.0),
            ]
        )
        assert _raw_versions(db) == [
            ("no-fingerprint-old", "target"),
            ("same-fingerprint-other-period", "other"),
        ]
        for query, indexes in (
            (
                _CURRENT_CLAIMS,
                (
                    "idx_kg_claim_fingerprint",
                    "idx_kg_authority_ref",
                    "idx_knowledge_graph_untracked_evidence_event",
                ),
            ),
            (
                _HISTORICAL_CLAIMS,
                (
                    "idx_kg_versions_claim_fingerprint",
                    "idx_kg_versions_correction_id",
                    "idx_knowledge_graph_versions_untracked_evidence_event",
                ),
            ),
        ):
            plan = "\n".join(
                row[3] for row in db.execute("EXPLAIN QUERY PLAN " + query, ('["target"]',))
            )
            for index in (
                *indexes,
                "idx_memory_claim_evidence_event",
                "idx_memory_corrections_source_event",
            ):
                assert index in plan, plan
            assert (
                "SCAN knowledge_graph" not in plan and "SCAN memory_corrections" not in plan
            ), plan

    async with aiosqlite.connect(path) as db:
        db.row_factory = aiosqlite.Row
        claims = await relationship_claims_for_events(db, ("target", "target"))
        assert list(claims) == [
            "authority",
            "ledger-current",
            "raw-current",
            "without-fingerprint",
            "history:authority-old",
            "history:ledger-old",
            "history:no-fingerprint-old",
        ]
        assert claims["without-fingerprint"].claim_fingerprint
        assert claims["history:authority-old"].correction_ids == ("c",)
        assert not await relationship_claims_for_events(db, ("unknown",))


@pytest.mark.asyncio
async def test_regular_versions_dont_duplicate_ledger_and_mutations_preserve_raw_lookups(
    tmp_path: Path,
) -> None:
    path = tmp_path / "memory.db"
    run_upgrade_database("memory_shared", path)
    ids = [f"evt-{i}" for i in range(50)]
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys = ON")
        for event_id in ids:
            _ledger(db, "common", event_id)
        _edge(db, "edge", "common", ids)
        before = db.total_changes
        for i in range(100):
            _version(db, f"v{i}", "common", ids, triple_id="edge")
        assert db.total_changes - before == 100
        assert _raw_versions(db) == []
        _edge(db, "manual-edge", "manual", ["raw-only"])
        _version(db, "raw-version", "manual", ["raw-only"], triple_id="manual-edge")
        assert _raw_versions(db) == [("raw-version", "raw-only")]
        db.execute(
            "UPDATE knowledge_graph SET triple_id = 'new-id' WHERE triple_id = 'manual-edge'"
        )
        assert db.execute("SELECT * FROM knowledge_graph_untracked_evidence").fetchall() == [
            ("new-id", "raw-only")
        ]
        db.execute("DELETE FROM knowledge_graph_versions WHERE version_id = 'raw-version'")
        db.execute(
            "UPDATE knowledge_graph_versions SET evidence_event_ids = ? WHERE version_id = 'v0'",
            ('["extra"]',),
        )
        assert _raw_versions(db) == [("v0", "extra")]
        _ledger(db, "common", "extra")
        assert _raw_versions(db) == []
        db.execute("DELETE FROM memory_claim_evidence_events WHERE event_id = 'extra'")
        assert _raw_versions(db) == [("v0", "extra")]
        db.execute(
            "UPDATE knowledge_graph_versions SET governance_complete = 0 WHERE version_id = 'v0'"
        )
        assert _raw_versions(db) == []
        db.execute(
            "UPDATE knowledge_graph_versions SET governance_complete = 1, claim_fingerprint = 'moved' WHERE version_id = 'v0'"
        )
        assert _raw_versions(db) == [("v0", "extra")]
        _ledger(db, "moved", "extra")
        db.execute(
            "UPDATE memory_claim_evidence_events SET event_id = 'changed' WHERE event_id = 'extra'"
        )
        assert _raw_versions(db) == [("v0", "extra")]
        db.execute("DELETE FROM knowledge_graph_versions WHERE version_id = 'v0'")
        assert _raw_versions(db) == []
        _ledger(db, "old", "withdrawn")
        _ledger(db, "new", "withdrawn")
        db.execute(
            "UPDATE memory_claim_evidence_events SET support_withdrawn_at = 9 WHERE claim_fingerprint = 'old'"
        )
    async with aiosqlite.connect(path) as db:
        db.row_factory = aiosqlite.Row
        await rewrite_claim_governance_identities(
            db,
            target_kind=CorrectionTargetKind.EDGE,
            rewrites=(ClaimGovernanceIdentityRewrite("old", "new", "semantic"),),
        )
        async with db.execute(
            "SELECT claim_fingerprint, support_withdrawn_at FROM memory_claim_evidence_events WHERE event_id = 'withdrawn'"
        ) as cur:
            assert [tuple(row) for row in await cur.fetchall()] == [("new", 9.0)]

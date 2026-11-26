"""Indexed provenance for preference retraction on upgraded and fresh memory stores."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import aiosqlite
import pytest
from alembic import command

from magi.db.runner import (
    MIGRATION_TARGETS,
    MigrationExecutionError,
    _build_config,
    run_upgrade_database,
)
from magi.memory.l2.assertions.source_event_claims import (
    _ASSERTION_CLAIMS,
    assertion_claims_for_events,
)
from magi.memory.l2.assertions.occurrence_stats import (
    ClaimRouteValueKey,
    load_routed_claim_occurrence_stats_on_connection,
    materialized_assertion_stats,
)
from magi.memory.l2.assertions.promotion_forgetting import assertion_route_keys_for_source_events


_PREVIOUS = "v62_graph_source_evidence"


def _assertion(db: sqlite3.Connection, key: str, fingerprint: str, evidence: object) -> None:
    db.execute(
        """
        INSERT INTO tom_trait_assertions(
            assertion_id, entity_id, entity_type, trait_family, trait_name, trait_value,
            confidence_score, evidence_events, volatility_index, source_domain, inference_depth,
            validation_state, first_inferred_at, last_validated_at, created_at, updated_at,
            slot_key, claim_fingerprint, status
        ) VALUES (?, 'user:self', 'user', 'preference', ?, 'light', 0.8, ?, 0.2, 'chat',
                  'explicit', 'stable', 1, 1, 1, 1, ?, ?, 'stable')
        """,
        (key, key, json.dumps(evidence), "slot:" + key, fingerprint),
    )


def _ledger(
    db: sqlite3.Connection, fingerprint: str, event_id: str, kind: str = "assertion"
) -> None:
    db.execute(
        """
        INSERT INTO memory_claim_evidence_events(target_kind, claim_fingerprint, event_id,
            observed_at, observed_from, observed_to, created_at) VALUES (?, ?, ?, 1, 1, 1, 1)
        """,
        (kind, fingerprint, event_id),
    )


def _raw_links(db: sqlite3.Connection) -> list[tuple[str, str]]:
    return db.execute("""
        SELECT assertion_id, event_id FROM tom_assertion_untracked_evidence
        ORDER BY assertion_id, event_id
    """).fetchall()


def _completed_rule(db: sqlite3.Connection, fingerprint: str, event_id: str) -> None:
    db.execute(
        """
        INSERT INTO memory_forget_claim_rules(rule_id, target_kind, claim_fingerprint,
            semantic_fingerprint, forget_kind, created_at) VALUES ('rule', 'assertion', ?, 's', 'event', 4)
        """,
        (fingerprint,),
    )
    db.execute(
        "INSERT INTO memory_forget_evidence_events(rule_id, event_id, created_at) VALUES ('rule', ?, 4)",
        (event_id,),
    )


@pytest.mark.asyncio
async def test_indexed_lookup_includes_snapshot_only_ledger_and_corrections_after_upgrade(
    tmp_path: Path,
) -> None:
    path = tmp_path / "memory.db"
    run_upgrade_database("memory_shared", path, revision=_PREVIOUS)
    with sqlite3.connect(path) as db:
        _assertion(db, "ledger-only", "single-owner", [])
        _assertion(db, "raw-only", "", json.dumps([" target "]))
        _assertion(db, "both", "covered", ["target", "target"])
        _assertion(db, "explicit-correction", "corrected", [])
        _assertion(db, "unrelated", "different", [])
        _ledger(db, "covered", "target")
        _ledger(db, "covered", "other")
        _ledger(db, "single-owner", "target")
        _ledger(db, "different", "target", kind="edge")
        _completed_rule(db, "covered", "other")
        db.execute("""
            INSERT INTO memory_source_event_tombstones(event_id, reason, created_at)
            VALUES ('target', 'pending cleanup', 2)
        """)
        db.execute("""
            INSERT INTO memory_corrections(correction_id, request_id, actor_id, target_kind,
                target_id, slot_key, claim_fingerprint, correction_kind, before_json,
                source_event_id, created_at)
            VALUES ('cor', 'request', 'user:self', 'assertion', 'explicit-correction', 'slot', 'corrected',
                    'record_error', '{}', 'target', 2)
        """)
        db.execute(
            "UPDATE tom_trait_assertions SET authority_ref = 'correction:cor' WHERE assertion_id = 'explicit-correction'"
        )

    run_upgrade_database("memory_shared", path)
    with sqlite3.connect(path) as db:
        assert _raw_links(db) == [("raw-only", "target")]
        assert db.execute("""
            SELECT event_id, support_withdrawn_at FROM memory_claim_evidence_events
            WHERE target_kind = 'assertion' AND claim_fingerprint = 'covered' ORDER BY event_id
        """).fetchall() == [("other", 4.0), ("target", None)]
        plan = "\n".join(
            row[3] for row in db.execute("EXPLAIN QUERY PLAN " + _ASSERTION_CLAIMS, ('["target"]',))
        )
        for index in (
            "idx_tom_assertions_claim",
            "idx_tom_assertions_authority",
            "idx_tom_untracked_event",
            "idx_tom_memberships_event",
            "idx_memory_claim_evidence_event",
            "idx_memory_corrections_source_event",
        ):
            assert index in plan, plan
        for table in ("tom_trait_assertions", "memory_claim_evidence_events", "memory_corrections"):
            assert f"SCAN {table}" not in plan, plan

    async with aiosqlite.connect(path) as db:
        db.row_factory = aiosqlite.Row
        candidates = await assertion_claims_for_events(db, ("target", "target"))
        assert list(candidates) == ["both", "explicit-correction", "ledger-only", "raw-only"]
        assert candidates["raw-only"].evidence_event_ids == ("target",)
        assert candidates["raw-only"].claim_fingerprint
        assert candidates["explicit-correction"].correction_ids == ("cor",)
        assert not await assertion_claims_for_events(db, ("unknown",))


def test_sparse_index_tracks_snapshot_and_membership_changes_in_their_transaction(
    tmp_path: Path,
) -> None:
    path = tmp_path / "memory.db"
    run_upgrade_database("memory_shared", path)
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys = ON")
        _assertion(db, "p", "f", ["a", "b", "b"])
        assert _raw_links(db) == [("p", "a"), ("p", "b")]
        _ledger(db, "f", "a")
        db.execute("INSERT INTO tom_assertion_evidence_memberships VALUES ('p', 'f', 'a')")
        assert _raw_links(db) == [("p", "b")]
        db.execute("UPDATE tom_assertion_evidence_memberships SET event_id = 'b'")
        assert _raw_links(db) == [("p", "a")]
        db.execute("UPDATE tom_trait_assertions SET evidence_events = 'not-json'")
        assert not _raw_links(db)
        db.execute(
            """UPDATE tom_trait_assertions SET evidence_events = '["b"]', claim_fingerprint = 'new'"""
        )
        assert _raw_links(db) == [("p", "b")]
        db.execute("UPDATE tom_assertion_evidence_memberships SET claim_fingerprint = 'new'")
        assert not _raw_links(db)
        db.execute("DELETE FROM tom_assertion_evidence_memberships")
        assert _raw_links(db) == [("p", "b")]
        db.execute("SAVEPOINT remove_preference")
        db.execute("DELETE FROM tom_trait_assertions")
        assert not _raw_links(db)
        db.execute("ROLLBACK TO remove_preference")
        assert _raw_links(db) == [("p", "b")]


@pytest.mark.asyncio
async def test_upgrade_only_recovers_unambiguous_assertion_evidence_ownership(
    tmp_path: Path,
) -> None:
    path = tmp_path / "memory.db"
    run_upgrade_database("memory_shared", path, revision=_PREVIOUS)
    with sqlite3.connect(path) as db:
        _assertion(db, "single", "only", [])
        _assertion(db, "earlier", "repeated", ["out-of-period"])
        _assertion(db, "later", "repeated", [])
        db.executemany(
            "UPDATE tom_trait_assertions SET valid_from = ?, valid_to = ? WHERE assertion_id = ?",
            [(10, 15, "earlier"), (20, 30, "later"), (100, 105, "single")],
        )
        for event_id in ("out-of-period", "previous", "current", "ambiguous", "gap"):
            _ledger(db, "repeated", event_id)
        for event_id in ("withdrawn", "out-of-period", "blocked"):
            _ledger(db, "only", event_id)
        db.executemany(
            """UPDATE memory_claim_evidence_events SET observed_from = ?, observed_to = ?
               WHERE event_id = ? AND claim_fingerprint = 'repeated'""",
            [
                (22, 22, "out-of-period"),
                (14, 14, "previous"),
                (20, 20, "current"),
                (11, 22, "ambiguous"),
                (15, 15, "gap"),
            ],
        )
        _completed_rule(db, "only", "withdrawn")
        db.execute("""
            INSERT INTO memory_corrections(correction_id, request_id, actor_id, target_kind,
                target_id, slot_key, claim_fingerprint, correction_kind, before_json, created_at)
            VALUES ('cor', 'request', 'user:self', 'assertion', 'single', 'slot:single', 'only',
                    'record_error', '{}', 0)
        """)
        db.execute("""
            INSERT INTO memory_correction_rules(rule_id, correction_id, target_kind, rule_kind,
                slot_key, claim_fingerprint, created_at)
            VALUES ('block', 'cor', 'assertion', 'block_claim', 'slot:single', 'only', 0)
        """)
        db.execute("""
            INSERT INTO memory_correction_evidence_events(correction_id, event_id, target_kind, created_at)
            VALUES ('cor', 'blocked', 'assertion', 1)
        """)

    run_upgrade_database("memory_shared", path)
    with sqlite3.connect(path) as db:
        assert db.execute("""
            SELECT assertion_id, claim_fingerprint, event_id FROM tom_assertion_evidence_memberships
            ORDER BY assertion_id, event_id
        """).fetchall() == [
            ("earlier", "repeated", "out-of-period"),
            ("earlier", "repeated", "previous"),
            ("later", "repeated", "current"),
            ("single", "only", "out-of-period"),
        ]
    async with aiosqlite.connect(path) as db:
        db.row_factory = aiosqlite.Row
        assert set(await assertion_claims_for_events(db, ("previous",))) == {"earlier"}
        assert set(await assertion_claims_for_events(db, ("ambiguous",))) == {"earlier", "later"}
        await db.execute(
            "DELETE FROM tom_assertion_evidence_memberships WHERE event_id = 'previous'"
        )
        await db.execute("""
            UPDATE memory_claim_evidence_events SET support_withdrawn_at = 50
            WHERE event_id IN ('previous', 'ambiguous')
        """)
        await db.commit()
    async with aiosqlite.connect(path) as db:
        db.row_factory = aiosqlite.Row
        assert not await assertion_claims_for_events(db, ("previous", "ambiguous", "withdrawn"))
        await db.execute("""
            UPDATE tom_trait_assertions SET evidence_events = '["previous"]' WHERE assertion_id = 'earlier'
        """)
        assert set(await assertion_claims_for_events(db, ("previous",))) == {"earlier"}
        await db.execute("""
            UPDATE tom_trait_assertions SET evidence_events = '["current"]' WHERE assertion_id = 'earlier'
        """)
        assert set(await assertion_claims_for_events(db, ("current",))) == {"earlier", "later"}


def test_migration_failure_is_atomic_and_downgrade_protects_applied_withdrawals(
    tmp_path: Path,
) -> None:
    path = tmp_path / "memory.db"
    run_upgrade_database("memory_shared", path, revision=_PREVIOUS)
    with sqlite3.connect(path) as db:
        _assertion(db, "p", "f", ["a"])
        _ledger(db, "f", "a")
        _completed_rule(db, "f", "a")
        db.execute("""
            CREATE TRIGGER fail_backfill BEFORE UPDATE OF support_withdrawn_at ON memory_claim_evidence_events
            BEGIN SELECT RAISE(ABORT, 'fail backfill'); END
        """)
    with pytest.raises(MigrationExecutionError):
        run_upgrade_database("memory_shared", path)
    with sqlite3.connect(path) as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE name = 'tom_assertion_untracked_evidence'"
        ).fetchone()
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (_PREVIOUS,)
        db.execute("DROP TRIGGER fail_backfill")

    run_upgrade_database("memory_shared", path)
    target = next(target for target in MIGRATION_TARGETS if target.name == "memory_shared")
    with pytest.raises(RuntimeError, match="Cannot downgrade retained assertion"):
        command.downgrade(_build_config(target, path), _PREVIOUS)
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT support_withdrawn_at FROM memory_claim_evidence_events"
        ).fetchone() == (4.0,)
        db.execute("DELETE FROM memory_claim_evidence_events")
    command.downgrade(_build_config(target, path), _PREVIOUS)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (_PREVIOUS,)
        assert db.execute("SELECT evidence_events FROM tom_trait_assertions").fetchone() == (
            '["a"]',
        )


def _add_unrelated_routes(path: Path, start: int, stop: int) -> None:
    with sqlite3.connect(path) as db:
        for number in range(start, stop):
            claim = f"p{number}"
            event = f"e{number}"
            slot = f"slot:{claim}"
            _assertion(db, claim, claim, [event])
            db.execute(
                """
                INSERT INTO l2_grounded_claims(claim_id, identity_key, extractor_contract_version,
                    evidence_rule_version, origin_attempt_key, profile_id, user_id, subject_ref,
                    subject_type, canonical_predicate, fact_kind, object_type, polarity,
                    specificity, confidence, object_value_json, object_surface, temporal_cue,
                    availability, created_at, updated_at)
                VALUES (?, ?, 1, 1, ?, 'chat.user_message', 'u1', 'user:u1', 'user', 'INTERESTED_IN',
                    'explicit_fact', 'topic', 'positive', 'concrete', 0.9, '"music"', 'music',
                    'recurring', 'active', 1, 1)
            """,
                (claim, claim, claim),
            )
            db.execute(
                """
                INSERT INTO l2_claim_evidence(claim_id, event_id, link_role, required_for_grounding,
                    event_time, timestamp_confidence, timestamp_quality, evidence_rule_version,
                    evidence_mode, source_type, source_domain, author_type, evidence_class, created_at)
                VALUES (?, ?, 'supporting', 1, 1, 'exact', 'exact', 1, 'direct', 'chat', 'user_authored',
                    'user', 'user_self_report', 1)
            """,
                (claim, event),
            )
            db.execute(
                """
                INSERT INTO l2_claim_entity_refs(claim_id, ref_role, entity_id, resolution_version, created_at)
                VALUES (?, 'subject', 'user:u1', 1, 1)
            """,
                (claim,),
            )
            for kind, outcome, details in (
                ("route", "routed", json.dumps({"value_fingerprint": f"v{number}"})),
                ("assertion", "projected", None),
            ):
                db.execute(
                    """
                    INSERT INTO l2_claim_projection_outcomes(outcome_id, claim_id, attempt_key,
                        target_kind, target_id, target_slot_key, route_contract_version,
                        outcome, details_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 1)
                """,
                    (claim + kind, claim, claim, kind, claim, slot, outcome, details),
                )


@pytest.mark.asyncio
@pytest.mark.parametrize("analyze", [False, True])
async def test_route_lookup_and_occurrence_stats_only_visit_affected_claims(
    tmp_path: Path,
    analyze: bool,
) -> None:
    path = tmp_path / "memory.db"
    run_upgrade_database("memory_shared", path)
    key = ClaimRouteValueKey("slot:p5", "v5")
    costs: list[tuple[int, int, int]] = []
    for start, stop in ((0, 64), (64, 1024)):
        _add_unrelated_routes(path, start, stop)
        async with aiosqlite.connect(path) as db:
            db.row_factory = aiosqlite.Row
            if analyze:
                await db.execute("ANALYZE")
            steps = 0

            def count_steps() -> int:
                nonlocal steps
                steps += 1
                return 0

            await db.set_progress_handler(count_steps, 1)
            assert await assertion_route_keys_for_source_events(db, event_ids=("e5",)) == {
                "p5": {key}
            }
            route_cost = steps
            steps = 0
            stats = await load_routed_claim_occurrence_stats_on_connection(db, keys=(key,))
            assert stats[key].supporting_event_ids == ("e5",)
            occurrence_cost = steps
            steps = 0
            materialized = await materialized_assertion_stats(db, ["p5"])
            assert materialized["p5"].evidence_count == 1
            costs.append((route_cost, occurrence_cost, steps))

    # SQLite versions may choose different join orders for small tables. A
    # sixteenfold increase in unrelated Claims must not add proportional work.
    for before, after in zip(*costs):
        assert after <= before * 2, costs

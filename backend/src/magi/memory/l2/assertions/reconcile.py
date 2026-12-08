"""Snapshot evolution and reconciliation helpers for the L2 cognition store."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ....core.logger import get_logger
from ....core.sqlite import sqlite_connection_async
from ..assertion_display import FactCompleteness, decorate_assertion_display, render_assertion_fact
from ..models import ReconciledTraitOutcome
from ..retrieval.assertions import AssertionQueries
from .occurrence_stats import materialized_assertion_stats
from .reconcile_state import recommend_snapshot_field
from .state_machine import derive_validation_state
from .support import active_assertion_evidence, assertion_evidence_records

logger = get_logger(__name__)


@dataclass(slots=True)
class _ReconciledAssertionWrite:
    assertion_id: str
    status: str
    confidence: float
    last_seen: float
    outcome: ReconciledTraitOutcome
    expected: dict[str, Any]

    @property
    def changed(self) -> bool:
        return (
            self.expected["validation_state"] != self.status
            or self.expected["status"] != self.status
            or self.expected["confidence_score"] != self.confidence
            or self.expected["last_validated_at"] != self.last_seen
        )


class AssertionReconciler:
    """Recompute assertion state from its independent evidence."""

    def __init__(
        self,
        db_path: str,
        *,
        assertions: AssertionQueries,
        evidence_keys: Callable[[list[str]], Awaitable[dict[str, str]]],
    ) -> None:
        self._db_path = db_path
        self._assertions = assertions
        self._evidence_keys = evidence_keys

    async def reconcile_entity(
        self,
        *,
        entity_id: str,
        entity_type: str | None = None,
        evidence_timestamps: dict[str, float] | None = None,
        changes_only: bool = False,
    ) -> list[ReconciledTraitOutcome]:
        """Re-evaluate assertion confidence and stability for one entity."""
        assertions = await self._active_reconcile_assertions(
            entity_id=entity_id,
            entity_type=entity_type,
        )
        if not assertions:
            return []
        assertions = await decorate_assertion_display(self._db_path, assertions)

        assertion_ids = [row["assertion_id"] for row in assertions]
        async with sqlite_connection_async(self._db_path) as db:
            await db.execute("BEGIN")
            routed = await materialized_assertion_stats(db, assertion_ids)
            direct = await assertion_evidence_records(
                db, (identity for identity in assertion_ids if identity not in routed),
            )
        direct_support = {
            row["assertion_id"]: active_assertion_evidence(
                direct.get(row["assertion_id"], ()), row["evidence_events"]
            ).event_ids
            for row in assertions
            if row["assertion_id"] not in routed
        }
        source_ids = {event_id for ids in direct_support.values() for event_id in ids}
        groups = await self._evidence_keys(sorted(source_ids)) if source_ids else {}
        normalized_entity_type = entity_type or assertions[0]["entity_type"]
        writes = []
        for assertion in assertions:
            identity = assertion["assertion_id"]
            if identity in routed:
                support_ids = list(routed[identity].supporting_event_ids)
                count = routed[identity].evidence_count
            else:
                support_ids = direct_support[identity]
                count = len({groups[event_id] for event_id in support_ids if event_id in groups})
            writes.append(
                self._reconciled_assertion_write(
                    assertion,
                    entity_id=entity_id,
                    entity_type=normalized_entity_type,
                    evidence_timestamps=evidence_timestamps,
                    support_event_ids=support_ids,
                    evidence_count=count,
                )
            )
        if changes_only:
            writes = [write for write in writes if write.changed]
        outcomes = await self._write_reconciled_assertions(writes)
        _log_reconcile_outcomes(
            entity_id=entity_id,
            entity_type=normalized_entity_type,
            outcomes=outcomes,
        )
        return outcomes

    async def _active_reconcile_assertions(
        self,
        *,
        entity_id: str,
        entity_type: str | None,
    ) -> list[dict[str, Any]]:
        assertions = await self._assertions.list_tom_assertions(
            entity_id=entity_id,
            entity_type=entity_type,
            limit=500,
        )
        inactive_statuses = {"superseded", "archived", "expired", "user_rejected"}
        return [
            item
            for item in assertions
            if item.get("status", item["validation_state"]) not in inactive_statuses
        ]

    def _reconciled_assertion_write(
        self,
        assertion: dict[str, Any],
        *,
        entity_id: str,
        entity_type: str,
        evidence_timestamps: dict[str, float] | None,
        support_event_ids: list[str],
        evidence_count: int,
    ) -> _ReconciledAssertionWrite:
        evidence_events = [str(item) for item in assertion.get("evidence_events", [])]
        first_seen, last_seen = _assertion_seen_bounds(
            assertion,
            evidence_events=support_event_ids,
            evidence_timestamps=evidence_timestamps,
        )
        time_span_hours = max(0.0, (last_seen - first_seen) / 3600.0)
        status, confidence, stability_kind = derive_validation_state(
            current_state=str(assertion["validation_state"]),
            current_confidence=float(assertion["confidence_score"]),
            evidence_count=evidence_count,
            time_span_hours=time_span_hours,
            trait_name=str(assertion["trait_name"]),
            user_feedback=assertion.get("user_feedback"),
        )
        return _ReconciledAssertionWrite(
            assertion_id=str(assertion["assertion_id"]),
            expected=dict(assertion),
            status=status,
            confidence=confidence,
            last_seen=last_seen,
            outcome=self._reconciled_trait_outcome(
                assertion,
                entity_id=entity_id,
                entity_type=entity_type,
                evidence_events=evidence_events,
                status=status,
                confidence=confidence,
                time_span_hours=time_span_hours,
                stability_kind=stability_kind,
            ),
        )

    def _reconciled_trait_outcome(
        self,
        assertion: dict[str, Any],
        *,
        entity_id: str,
        entity_type: str,
        evidence_events: list[str],
        status: str,
        confidence: float,
        time_span_hours: float,
        stability_kind: str,
    ) -> ReconciledTraitOutcome:
        trait_name = str(assertion["trait_name"])
        fact = render_assertion_fact(assertion)
        return ReconciledTraitOutcome(
            entity_id=entity_id,
            entity_type=entity_type,
            trait_name=trait_name,
            winning_value=str(assertion["trait_value"]),
            status=status,
            confidence=confidence,
            evidence_event_ids=evidence_events,
            time_span_hours=round(time_span_hours, 2),
            stability_kind=stability_kind,
            recommended_snapshot_field=recommend_snapshot_field(
                trait_name=trait_name,
                status=status,
            ),
            fact_completeness=fact.completeness.value,
            natural_summary=fact.text if fact.completeness == FactCompleteness.COMPLETE and fact.text else "",
            expires_at=(
                float(assertion["expires_at"]) if assertion.get("expires_at") is not None else None
            ),
            trait_family=str(assertion.get("trait_family") or "").strip(),
            source_assertion_id=str(assertion.get("assertion_id") or "").strip(),
        )

    async def _write_reconciled_assertions(
        self,
        writes: list[_ReconciledAssertionWrite],
    ) -> list[ReconciledTraitOutcome]:
        """Publish only results whose source snapshot still matches storage."""
        if not writes:
            return []
        snapshot_matches = """
            WHERE assertion_id = ?
              AND status NOT IN ('superseded', 'archived', 'expired', 'invalidated', 'user_rejected', 'shadow')
              AND updated_at IS ? AND status IS ? AND validation_state IS ?
              AND confidence_score IS ? AND trait_value IS ?
              AND NULLIF(user_feedback, '') IS ? AND NULLIF(user_feedback_at, 0) IS ?
              AND json(COALESCE(evidence_events, '[]')) = json(?)
              AND first_inferred_at IS ? AND last_validated_at IS ?
        """
        now = time.time()
        committed: list[ReconciledTraitOutcome] = []
        async with sqlite_connection_async(self._db_path) as db:
            for write in writes:
                expected = write.expected
                snapshot = (
                    write.assertion_id,
                    expected["updated_at"], expected["status"], expected["validation_state"],
                    expected["confidence_score"], expected["trait_value"],
                    expected.get("user_feedback"), expected.get("user_feedback_at"),
                    json.dumps(expected.get("evidence_events") or []),
                    expected["first_inferred_at"], expected["last_validated_at"],
                )
                if write.changed:
                    result = await db.execute(
                        """UPDATE tom_trait_assertions
                           SET confidence_score = ?, validation_state = ?, status = ?,
                               last_validated_at = ?, updated_at = ? """ + snapshot_matches,
                        (write.confidence, write.status, write.status, write.last_seen, now, *snapshot),
                    )
                    current = result.rowcount == 1
                else:
                    current = bool(await db.execute_fetchall(
                        "SELECT 1 FROM tom_trait_assertions " + snapshot_matches, snapshot,
                    ))
                if current:
                    committed.append(write.outcome)
            await db.commit()
        return committed


def _assertion_seen_bounds(
    assertion: dict[str, Any],
    *,
    evidence_events: list[str],
    evidence_timestamps: dict[str, float] | None,
) -> tuple[float, float]:
    timestamps = sorted(
        float(evidence_timestamps[item])
        for item in evidence_events
        if evidence_timestamps and item in evidence_timestamps
    )
    if timestamps:
        return timestamps[0], timestamps[-1]
    return float(assertion["first_inferred_at"]), float(assertion["last_validated_at"])


def _log_reconcile_outcomes(
    *,
    entity_id: str,
    entity_type: str,
    outcomes: list[ReconciledTraitOutcome],
) -> None:
    status_counts: dict[str, int] = {}
    for item in outcomes:
        status = str(item.status or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
    logger.info(
        "L2 reconcile entity completed",
        entity_id=entity_id,
        entity_type=entity_type,
        outcome_count=len(outcomes),
        status_counts=status_counts,
    )

"""Transactional writes for L2 assertions and their supporting evidence."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import asdict, dataclass
from typing import Any, Dict

import aiosqlite

from ....core.logger import get_logger
from ....core.sqlite import sqlite_connection_async
from ..batch_models import L2ProjectionLease
from ..chat_changes import check_chat_edit, record_chat_change, record_chat_edit
from ..claims.outcomes import (
    ClaimTargetOutcomeContext,
    append_claim_target_outcomes_on_connection,
)
from ..corrections.fingerprints import assertion_claim_fingerprint
from ..corrections.evidence_ledger import append_claim_evidence_event_ids
from ..corrections.forget_governance import (
    append_forget_evidence_event_ids,
    filter_candidate_evidence_by_forget_rules,
)
from ..corrections.models import CorrectionTargetKind
from ..corrections.policy import (
    CORRECTION_GOVERNED_EVIDENCE_ACTIONS,
    CorrectionPolicyAction,
    CorrectionPolicyDecision,
    CorrectionPolicyEvaluator,
)
from ..corrections.repository import MemoryCorrectionRepository
from ..projection.fencing import (
    assert_current_projection_attempt,
    assert_projection_attempt_key,
    normalize_projection_leases,
)
from ..storage.database import CognitionDatabase
from ..storage.utils import max_evidence_event_ids
from .chat_directives import can_apply_instruction, governed_instruction, retire_forbidden_address
from .candidate_normalization import (
    canonicalize_trait_value,
    coerce_assertion_expires_at,
    normalize_assertion_candidate,
    same_value_lifecycle_candidate,
)
from .settings import (
    CONTRADICTED_CONFIDENCE_CEILING,
    USER_CONFIRMED_CONFIDENCE_FLOOR,
    assertion_float_setting,
)
from .source_tier import source_tier
from .state_machine import compute_confidence, derive_validation_state
from .support import active_assertion_evidence, assertion_evidence_records, link_assertion_evidence

logger = get_logger(__name__)


_INSERT_SQL = """
INSERT INTO tom_trait_assertions(
    assertion_id, entity_id, entity_type, trait_family, trait_name, trait_value,
    confidence_score, evidence_events, volatility_index, source_domain,
    inference_depth, validation_state, first_inferred_at, last_validated_at,
    target_entity_id, target_entity_type, target_scope, temporal_scope,
    decay_policy, decay_anchor_at, context_ref_id, expires_at,
    status, memory_subdomain, natural_summary,
    created_at, updated_at, slot_key, claim_fingerprint, authority_ref,
    version_root_id, previous_version_id, valid_from, valid_to, scope_key, scope_json,
    semantic_lineage_key, target_window_json
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_ACTIVE_ASSERTION_SQL = """
SELECT * FROM tom_trait_assertions
WHERE slot_key = ? AND scope_key = ?
  AND status NOT IN ('superseded', 'archived', 'expired', 'user_rejected', 'shadow')
ORDER BY updated_at DESC
LIMIT 1
"""

_SUPERSEDE_ASSERTION_SQL = """
UPDATE tom_trait_assertions
SET status = 'superseded', superseded_by = ?, superseded_at = ?, updated_at = ?,
    valid_to = ?
WHERE assertion_id = ?
"""


@dataclass(slots=True)
class AssertionMergeContext:
    """Computed comparison between an existing assertion and a new candidate."""

    existing_value: str
    next_value: str
    existing_temporal_scope: str
    merged_evidence: list[str]
    first_inferred_at: float
    last_validated_at: float
    candidate_tier: str
    existing_tier: str

    @property
    def value_changed(self) -> bool:
        return self.existing_value != self.next_value

    @property
    def inferred_conflicts_with_authoritative(self) -> bool:
        return (
            self.candidate_tier == "inferred"
            and self.existing_tier == "authoritative"
            and self.value_changed
        )

    @property
    def should_update_volatile_in_place(self) -> bool:
        return self.value_changed and self.existing_temporal_scope in ("session", "momentary")


@dataclass(slots=True)
class _AssertionWriteResult:
    assertion_id: str
    triggered_stable: bool = False
    should_notify: bool = True
    governance_action: CorrectionPolicyAction = CorrectionPolicyAction.ACCEPT_ACTIVE
    persisted: bool = True
    changed: bool = True
    claim_outcomes_written: bool = False
    reason_code: str | None = None


async def _record_post_turn_receipt(
    db: aiosqlite.Connection, effect_key: str | None, result: _AssertionWriteResult, now: float,
) -> None:
    if effect_key:
        await db.execute(
            "INSERT INTO post_turn_effect_receipts VALUES (?, ?, ?)",
            (effect_key, json.dumps(asdict(result)), now),
        )


def build_assertion_merge_context(
    existing: Any,
    normalized_candidate: Dict[str, Any],
) -> AssertionMergeContext:
    """Compare an existing assertion row with a normalized candidate."""
    same_value = canonicalize_trait_value(existing["trait_value"]) == canonicalize_trait_value(
        normalized_candidate["trait_value"]
    )
    merged_evidence = sorted(
        (set(json.loads(existing["evidence_events"] or "[]")) if same_value else set()).union(
            normalized_candidate["evidence_events"]
        )
    )
    evidence_cap = max_evidence_event_ids()
    if len(merged_evidence) > evidence_cap:
        merged_evidence = merged_evidence[-evidence_cap:]

    return AssertionMergeContext(
        existing_value=canonicalize_trait_value(existing["trait_value"]),
        next_value=canonicalize_trait_value(normalized_candidate["trait_value"]),
        existing_temporal_scope=str(existing["temporal_scope"] or "session"),
        merged_evidence=merged_evidence,
        first_inferred_at=min(
            float(existing["first_inferred_at"]) if same_value else float("inf"),
            float(normalized_candidate["first_inferred_at"]),
        ),
        last_validated_at=max(
            float(existing["last_validated_at"]) if same_value else 0.0,
            float(normalized_candidate["last_validated_at"]),
        ),
        candidate_tier=source_tier(
            source_domain=normalized_candidate.get("source_domain"),
            user_feedback=None,  # a fresh candidate carries no feedback yet
        ),
        existing_tier=source_tier(
            source_domain=existing["source_domain"],
            user_feedback=existing["user_feedback"],
        ),
    )


def _assertion_insert_values(
    *,
    assertion_id: str,
    candidate: Dict[str, Any],
    trait_name: str,
    trait_value: str,
    confidence: float,
    evidence_events: list[str],
    validation_state: str,
    first_inferred_at: float,
    last_validated_at: float,
    status: str,
    now: float,
    version_root_id: str | None = None,
    previous_version_id: str | None = None,
) -> tuple[Any, ...]:
    return (
        assertion_id,
        candidate["entity_id"],
        candidate["entity_type"],
        candidate["trait_family"],
        trait_name,
        trait_value,
        confidence,
        json.dumps(evidence_events[-max_evidence_event_ids():], ensure_ascii=False),
        float(candidate["volatility_index"]),
        candidate["source_domain"],
        candidate["inference_depth"],
        validation_state,
        first_inferred_at,
        last_validated_at,
        candidate["target_entity_id"],
        candidate["target_entity_type"],
        candidate["target_scope"],
        candidate["temporal_scope"],
        candidate["decay_policy"],
        candidate["decay_anchor_at"],
        candidate["context_ref_id"],
        candidate["expires_at"],
        status,
        candidate["memory_subdomain"],
        candidate["natural_summary"],
        now,
        now,
        candidate["slot_key"],
        candidate["claim_fingerprint"],
        None,
        version_root_id or assertion_id,
        previous_version_id,
        (
            candidate.get("valid_from")
            if candidate.get("valid_from") is not None or candidate.get("valid_to") is not None
            else candidate["first_inferred_at"]
        ),
        candidate.get("valid_to"),
        candidate["scope_key"],
        candidate["scope_json"],
        candidate["semantic_lineage_key"],
        candidate["target_window_json"],
    )


async def _update_assertion_if_changed(
    db: aiosqlite.Connection,
    existing: aiosqlite.Row,
    fields: dict[str, Any],
    now: float,
) -> bool:
    """Update matching fields and their revision together under the write transaction."""
    if all(existing[name] == value for name, value in fields.items()):
        return False
    assignments = ", ".join(f"{name} = ?" for name in fields)
    await db.execute(
        f"UPDATE tom_trait_assertions SET {assignments}, updated_at = ? WHERE assertion_id = ?",
        (*fields.values(), now, existing["assertion_id"]),
    )
    return True


def _time_span_hours(first_inferred_at: float, last_validated_at: float) -> float:
    return max(0.0, (last_validated_at - first_inferred_at) / 3600.0)


def _initial_assertion_state(
    candidate: Dict[str, Any],
    *,
    trait_name: str,
    evidence_count: int,
    time_span_hours: float = 0.0,
) -> tuple[str, float]:
    base_confidence = max(
        float(candidate.get("confidence_score", 0.0) or 0.0),
        compute_confidence(evidence_count),
    )
    validation_state, confidence, _ = derive_validation_state(
        current_state=str(candidate.get("validation_state", "tentative") or "tentative"),
        current_confidence=base_confidence,
        evidence_count=evidence_count,
        time_span_hours=time_span_hours,
        trait_name=trait_name,
        user_feedback=None,
    )
    return validation_state, confidence


def _merged_assertion_state(
    *,
    merge_context: AssertionMergeContext,
    trait_name: str,
    current_state: str,
    current_confidence: float,
    user_feedback: Any,
    evidence_count: int,
) -> tuple[str, float]:
    base_confidence = compute_confidence(evidence_count)
    validation_state, confidence, _ = derive_validation_state(
        current_state=current_state,
        current_confidence=max(base_confidence, current_confidence),
        evidence_count=evidence_count,
        time_span_hours=_time_span_hours(
            merge_context.first_inferred_at,
            merge_context.last_validated_at,
        ),
        trait_name=trait_name,
        user_feedback=user_feedback,
    )
    return validation_state, confidence


class AssertionWriter:
    """Write assertions, their evidence and projection receipts atomically."""

    def __init__(
        self,
        database: CognitionDatabase,
        *,
        count_independent_evidence: Callable[[list[str]], Awaitable[int]],
        evidence_timestamps: Callable[[list[str]], Awaitable[dict[str, float]]],
        refresh_snapshot: Callable[[str, str], Awaitable[dict[str, Any] | None]],
        notify_change: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        self._db_path = database.db_path
        self._initialize = database.initialize
        self._count_independent_evidence = count_independent_evidence
        self._evidence_timestamps = evidence_timestamps
        self._refresh_snapshot = refresh_snapshot
        self._notify_change = notify_change

    async def upsert_assertion_candidate(
        self,
        candidate: Dict[str, Any],
        *,
        projection_leases: Iterable[L2ProjectionLease] = (),
        post_turn_effect_key: str | None = None,
    ) -> str:
        """Persist a normalized assertion candidate."""
        result = await self.upsert(
            candidate,
            projection_leases=projection_leases,
            post_turn_effect_key=post_turn_effect_key,
        )
        return result.assertion_id

    async def save_profile_assertion(self, candidate: dict[str, Any]) -> str:
        """Apply an explicit personal profile edit through the governed write boundary."""
        if (
            candidate.get("source_domain") != "settings_profile"
            or not candidate.get("evidence_events")
            or candidate.get("entity_type") != "user"
            or candidate.get("target_entity_id")
            or candidate.get("scope")
            or candidate.get("valid_to") is not None
        ):
            raise ValueError("Expected a global, user-authored profile update with audit evidence")
        result = await self.upsert(candidate, profile_edit=True)
        if not result.persisted:
            raise ValueError("Profile update conflicts with a memory correction or withdrawal")
        return result.assertion_id

    async def upsert_derived_assertion(self, candidate: dict[str, Any]) -> bool:
        """Report whether the governed write changed an assertion or its evidence."""
        result = await self.upsert(candidate, derived_from_observations=True)
        return result.persisted and result.changed

    async def upsert_assertion_candidate_with_receipt(
        self,
        candidate: Dict[str, Any],
        *,
        claim_outcome_context: ClaimTargetOutcomeContext,
        projection_leases: Iterable[L2ProjectionLease] = (),
    ) -> dict[str, Any]:
        """Atomically persist an assertion, Claim outcomes, and a receipt."""

        lease_items = list(projection_leases)
        if not lease_items:
            raise ValueError("projection_leases are required for assertion receipts")
        result = await self.upsert(
            candidate,
            claim_outcome_context=claim_outcome_context,
            projection_leases=lease_items,
        )
        return {
            "assertion_id": result.assertion_id,
            "governance_action": result.governance_action.value,
            "persisted": result.persisted,
            "reason_code": result.reason_code,
        }

    async def upsert(
        self,
        candidate: Dict[str, Any],
        *,
        claim_outcome_context: ClaimTargetOutcomeContext | None = None,
        projection_leases: Iterable[L2ProjectionLease] = (),
        post_turn_effect_key: str | None = None,
        derived_from_observations: bool = False,
        profile_edit: bool = False,
    ) -> _AssertionWriteResult:
        """Persist the candidate, its evidence and any requested receipt in one transaction."""
        await self._initialize()
        now = time.time()
        lease_items = normalize_projection_leases(projection_leases, required=False)
        if claim_outcome_context is not None:
            assert_projection_attempt_key(claim_outcome_context.attempt_key, lease_items)
        normalized_candidate = normalize_assertion_candidate(candidate, now=now)
        normalized_candidate["forget_fingerprint"] = assertion_claim_fingerprint(
            slot_key_value=str(normalized_candidate["slot_key"]),
            trait_value=normalized_candidate["trait_value"],
        )
        trait_name = str(candidate.get("trait_name", "")).strip()
        evidence_timestamps = await self._evidence_timestamps(
            list(normalized_candidate["evidence_events"])
        )

        async with sqlite_connection_async(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            try:
                if post_turn_effect_key:
                    async with db.execute(
                        "SELECT result_json FROM post_turn_effect_receipts WHERE effect_key=?", (post_turn_effect_key,),
                    ) as cursor:
                        receipt = await cursor.fetchone()
                    if receipt is not None:
                        saved = json.loads(receipt[0])
                        saved["governance_action"] = CorrectionPolicyAction(saved["governance_action"])
                        return _AssertionWriteResult(**saved)
                if lease_items:
                    await assert_current_projection_attempt(db, lease_items)
                original_evidence = list(normalized_candidate["evidence_events"])
                filtered_evidence = await filter_candidate_evidence_by_forget_rules(
                    db,
                    target_kind=CorrectionTargetKind.ASSERTION,
                    semantic_fingerprint=str(normalized_candidate["forget_fingerprint"]),
                    event_ids=original_evidence,
                    event_timestamps=evidence_timestamps,
                    observed_at=float(normalized_candidate["last_validated_at"]),
                    observed_from=float(normalized_candidate["first_inferred_at"]),
                    observed_to=float(normalized_candidate["last_validated_at"]),
                    entity_ids=(
                        str(normalized_candidate["entity_id"]),
                        str(normalized_candidate["target_entity_id"]),
                    ),
                )
                for rule_id, forgotten_event_ids in filtered_evidence.forgotten_by_rule.items():
                    await append_forget_evidence_event_ids(
                        db,
                        rule_id=rule_id,
                        event_ids=forgotten_event_ids,
                        created_at=now,
                    )
                normalized_candidate["evidence_events"] = list(filtered_evidence.retained_event_ids)
                normalized_candidate["forget_prechecked"] = bool(original_evidence)

                if original_evidence and not filtered_evidence.retained_event_ids:
                    policy = CorrectionPolicyDecision(
                        CorrectionPolicyAction.BLOCKED_BY_FORGET,
                        forget_rule_id=filtered_evidence.blocking_rule_id,
                    )
                    result = self._governed_noop_result(policy, normalized_candidate)
                    await self._append_atomic_claim_outcomes(
                        db,
                        context=claim_outcome_context,
                        candidate=normalized_candidate,
                        result=result,
                    )
                    await _record_post_turn_receipt(db, post_turn_effect_key, result, now)
                    await db.commit()
                    return result

                if filtered_evidence.has_forgotten_evidence:
                    retained_bounds = filtered_evidence.retained_observation_bounds
                    if retained_bounds is None:
                        raise RuntimeError("Retained assertion evidence has no observation bounds")
                    first_inferred_at, last_validated_at = retained_bounds
                    normalized_candidate["first_inferred_at"] = first_inferred_at
                    normalized_candidate["last_validated_at"] = last_validated_at
                    normalized_candidate["decay_anchor_at"] = last_validated_at
                    if candidate.get("expires_at") is None:
                        normalized_candidate["expires_at"] = coerce_assertion_expires_at(
                            None,
                            trait_family=str(normalized_candidate["trait_family"]),
                            trait_name=trait_name,
                            target_entity_id=str(normalized_candidate["target_entity_id"]),
                            anchor_at=last_validated_at,
                        )

                if (
                    claim_outcome_context is not None
                    and normalized_candidate.get("valid_from") is None
                    and normalized_candidate.get("valid_to") is None
                ):
                    # A new version starts with its own Claims, not accumulated older evidence.
                    async with db.execute(
                        """SELECT MIN(event_time) FROM l2_claim_evidence
                        WHERE claim_id IN (SELECT value FROM json_each(?))
                          AND event_id IN (SELECT value FROM json_each(?))
                          AND link_role = 'supporting'
                          AND timestamp_quality IN ('exact', 'calendar_anchor')
                          AND event_time > 0""",
                        (
                            json.dumps(claim_outcome_context.claim_ids),
                            json.dumps(normalized_candidate["evidence_events"]),
                        ),
                    ) as cursor:
                        current_occurrence = await cursor.fetchone()
                    if current_occurrence is not None and current_occurrence[0] is not None:
                        normalized_candidate["valid_from"] = float(current_occurrence[0])

                policy = await CorrectionPolicyEvaluator().evaluate_assertion(
                    db,
                    normalized_candidate,
                )
                await self._record_governed_candidate_evidence(
                    db,
                    policy=policy,
                    candidate=normalized_candidate,
                    now=now,
                )
                if profile_edit and policy.action != CorrectionPolicyAction.ACCEPT_ACTIVE:
                    result = self._governed_noop_result(policy, normalized_candidate)
                elif policy.action in {
                    CorrectionPolicyAction.BLOCKED_BY_CORRECTION,
                    CorrectionPolicyAction.BLOCKED_BY_FORGET,
                    CorrectionPolicyAction.REQUIRES_SCOPE,
                }:
                    result = self._governed_noop_result(policy, normalized_candidate)
                elif policy.action == CorrectionPolicyAction.ACCEPT_HISTORICAL:
                    result = await self._merge_historical_evidence(
                        db,
                        policy=policy,
                        candidate=normalized_candidate,
                        now=now,
                    )
                else:
                    existing = await self._fetch_active_assertion(db, normalized_candidate)
                    instruction = governed_instruction(normalized_candidate)
                    previous_id = str(existing["assertion_id"]) if existing else None
                    action = None
                    if profile_edit:
                        edit = candidate.get("chat_edit")
                        if edit is not None:
                            await check_chat_edit(db, edit=edit, current=existing)
                        result = await self._write_profile_edit(db, existing, normalized_candidate, trait_name, now)
                        if edit is not None:
                            await record_chat_edit(db, edit=edit, assertion_id=result.assertion_id, now=now)
                    elif (
                        instruction is not None
                        and policy.action == CorrectionPolicyAction.ACCEPT_ACTIVE
                        and await can_apply_instruction(db, instruction, normalized_candidate, existing)
                    ):
                        action = instruction.action
                        if action == "set" and existing and existing["trait_value"] != normalized_candidate["trait_value"]:
                            action = "change"
                        result = await self._write_profile_edit(db, existing, normalized_candidate, trait_name, now)
                    elif policy.action == CorrectionPolicyAction.CREATE_SHADOW:
                        existing = await self._load_authoritative_assertion(db, policy)
                        result = await self._shadow_authoritative_conflict(
                            db,
                            existing,
                            normalized_candidate,
                            trait_name,
                            build_assertion_merge_context(existing, normalized_candidate),
                            now,
                        )
                    elif existing is not None and existing["user_feedback"] == "confirmed":
                        from .observation_timeline import backfill_before_chat_choice
                        confirmed_merge = build_assertion_merge_context(existing, normalized_candidate)
                        historical = await backfill_before_chat_choice(
                            db, normalized_candidate, claim_outcome_context, confirmed=existing, now=now,
                        )
                        if historical is not None:
                            result = historical
                        elif confirmed_merge.value_changed:
                            result = await self._shadow_authoritative_conflict(
                                db, existing, normalized_candidate, trait_name, confirmed_merge, now,
                            )
                        else:
                            result = await self._merge_authoritative_evidence(
                                db, existing=existing, merge_context=confirmed_merge, now=now,
                            )
                    else:
                        from .observation_timeline import rebuild_observation_timeline
                        late_result = await rebuild_observation_timeline(
                            db, normalized_candidate, claim_outcome_context,
                            trait_name=trait_name, now=now,
                        )
                        if late_result is not None:
                            result = late_result
                        elif existing is None:
                            result = await self._insert_new_assertion(
                                db=db, candidate=normalized_candidate,
                                trait_name=trait_name, now=now,
                                derived_from_observations=derived_from_observations,
                            )
                        else:
                            result = await self._merge_existing_assertion(
                                db=db, existing=existing, candidate=normalized_candidate,
                                trait_name=trait_name, now=now,
                            )
                    if instruction and result.persisted and result.changed:
                        if instruction.action == "stop" and policy.action == CorrectionPolicyAction.ACCEPT_ACTIVE:
                            previous_id = await retire_forbidden_address(db, normalized_candidate, instruction, now)
                        if result.governance_action == CorrectionPolicyAction.CREATE_SHADOW:
                            if existing is None:
                                raise RuntimeError("A profile conflict requires a current assertion")
                            # A stop can retire a name while conflicting with an earlier prohibition.
                            previous_id = str(existing["assertion_id"])
                            action = "conflict" if result.should_notify else None
                        elif action is None and existing is None and result.should_notify:
                            action = "suggest"
                        if action:
                            await record_chat_change(
                                db, event_id=instruction.event_id, action=action, now=now,
                                assertion_id=result.assertion_id,
                                previous_assertion_id=previous_id if previous_id != result.assertion_id else None,
                            )
                changes_before_evidence = db.total_changes
                await append_claim_evidence_event_ids(
                    db,
                    target_kind=CorrectionTargetKind.ASSERTION,
                    claim_fingerprint=str(normalized_candidate["claim_fingerprint"]),
                    event_ids=normalized_candidate["evidence_events"],
                    observed_at=filtered_evidence.fallback_observed_at,
                    created_at=now,
                    event_timestamps=filtered_evidence.resolved_timestamps,
                    observed_from=filtered_evidence.fallback_observed_from,
                    observed_to=filtered_evidence.fallback_observed_to,
                    mark_missing_timestamps_approximate=True,
                    admitted=result.persisted,
                )
                if result.persisted and not result.claim_outcomes_written:
                    await link_assertion_evidence(
                        db, result.assertion_id, normalized_candidate["claim_fingerprint"],
                        normalized_candidate["evidence_events"],
                    )
                    result.changed |= db.total_changes > changes_before_evidence
                if not result.changed:
                    result.should_notify = False
                    result.triggered_stable = False
                await self._append_atomic_claim_outcomes(
                    db,
                    context=claim_outcome_context,
                    candidate=normalized_candidate,
                    result=result,
                )
                await _record_post_turn_receipt(db, post_turn_effect_key, result, now)
                await db.commit()
            except Exception:
                await db.rollback()
                raise

        await self._refresh_snapshot_after_stable(
            candidate=normalized_candidate,
            trait_name=trait_name,
            result=result,
        )
        await self._notify_assertion_change_after_write(
            candidate=normalized_candidate,
            trait_name=trait_name,
            result=result,
        )
        return result

    async def _write_profile_edit(
        self,
        db: aiosqlite.Connection,
        existing: aiosqlite.Row | None,
        candidate: dict[str, Any],
        trait_name: str,
        now: float,
    ) -> _AssertionWriteResult:
        """Confirm a field in the same transaction that admits its evidence and retires the old value."""
        if existing is None:
            result = await self._insert_new_assertion(db=db, candidate=candidate, trait_name=trait_name, now=now)
        else:
            merge = build_assertion_merge_context(existing, candidate)
            if merge.value_changed:
                result = await self._supersede_assertion(db, existing, candidate, trait_name, merge, now)
            else:
                result = await self._merge_authoritative_evidence(db, existing=existing, merge_context=merge, now=now)
        instruction = governed_instruction(candidate)
        confirmed_at = instruction.occurred_at if instruction else now
        await db.execute(
            """
            UPDATE tom_trait_assertions SET user_feedback = 'confirmed', user_feedback_at = ?,
                confidence_score = MAX(confidence_score, ?), validation_state = 'stable', status = 'stable',
                source_domain = ?, inference_depth = 'explicit', temporal_scope = 'stable',
                decay_policy = NULL, decay_anchor_at = ?, expires_at = NULL, memory_subdomain = 'semantic',
                natural_summary = '', updated_at = ?
            WHERE assertion_id = ?
            """,
            (
                confirmed_at, assertion_float_setting("user_confirmed_confidence_floor", USER_CONFIRMED_CONFIDENCE_FLOOR),
                candidate["source_domain"], now, now, result.assertion_id,
            ),
        )
        await db.execute(
            """UPDATE tom_trait_assertions SET status = 'archived', updated_at = ?
               WHERE slot_key = ? AND scope_key = ? AND status = 'shadow'""",
            (now, candidate["slot_key"], candidate["scope_key"]),
        )
        return _AssertionWriteResult(assertion_id=result.assertion_id, triggered_stable=True)

    async def confirm_review_on_connection(
        self,
        db: aiosqlite.Connection,
        candidate: dict[str, Any],
        *,
        review_id: str,
        action: str,
        now: float,
    ) -> tuple[str, str]:
        """Write the confirmed assertion inside the pending review's transaction."""
        normalized = normalize_assertion_candidate(candidate, now=now)
        existing = await self._fetch_active_assertion(db, normalized)
        trait_name = str(normalized["trait_name"])
        if existing is None:
            result = await self._insert_new_assertion(
                db=db, candidate=normalized, trait_name=trait_name, now=now,
            )
        else:
            result = await self._merge_existing_assertion(
                db=db, existing=existing, candidate=normalized, trait_name=trait_name, now=now,
            )
        await db.execute(
            """
            UPDATE tom_trait_assertions
            SET authority_ref = ?, user_feedback = ?, user_feedback_at = ?,
                source_domain = 'user_feedback', validation_state = 'stable',
                status = 'stable', confidence_score = MAX(confidence_score, 0.95),
                updated_at = ?
            WHERE assertion_id = ?
            """,
            (
                review_id,
                action,
                now,
                now,
                result.assertion_id,
            ),
        )
        return result.assertion_id, str(normalized["slot_key"])

    @staticmethod
    async def _append_atomic_claim_outcomes(
        db: aiosqlite.Connection,
        *,
        context: ClaimTargetOutcomeContext | None,
        candidate: Dict[str, Any],
        result: _AssertionWriteResult,
    ) -> None:
        if context is None or result.claim_outcomes_written:
            return
        persisted = bool(result.persisted)
        await append_claim_target_outcomes_on_connection(
            db,
            context=context,
            target_kind="assertion",
            target_id=result.assertion_id,
            target_slot_key=str(candidate.get("slot_key") or "") or None,
            outcome="projected" if persisted else "skipped",
            reason_code=(
                None if persisted else result.reason_code or result.governance_action.value
            ),
        )

    async def _record_governed_candidate_evidence(
        self,
        db: aiosqlite.Connection,
        *,
        policy: CorrectionPolicyDecision,
        candidate: Dict[str, Any],
        now: float,
    ) -> None:
        if policy.action == CorrectionPolicyAction.BLOCKED_BY_FORGET:
            if not policy.forget_rule_id:
                raise RuntimeError("Forgotten assertion write has no governance identity")
            await append_forget_evidence_event_ids(
                db,
                rule_id=policy.forget_rule_id,
                event_ids=candidate["evidence_events"],
                created_at=now,
            )
            return
        if policy.action not in CORRECTION_GOVERNED_EVIDENCE_ACTIONS:
            return
        if not policy.correction_id:
            raise RuntimeError("Governed assertion write has no correction identity")
        await MemoryCorrectionRepository(self._db_path).append_evidence_event_ids(
            db,
            correction_id=policy.correction_id,
            target_kind=CorrectionTargetKind.ASSERTION,
            event_ids=candidate["evidence_events"],
            created_at=now,
        )

    async def _fetch_active_assertion(
        self,
        db: aiosqlite.Connection,
        candidate: Dict[str, Any],
    ) -> Any | None:
        bounded = candidate.get("valid_to") is not None
        interval_filter = (
            "AND valid_from IS ? AND valid_to IS ?" if bounded else "AND valid_to IS NULL"
        )
        params: tuple[Any, ...] = (candidate["slot_key"], candidate["scope_key"])
        if bounded:
            params += (candidate.get("valid_from"), candidate.get("valid_to"))
        query = _ACTIVE_ASSERTION_SQL.replace(
            "ORDER BY updated_at DESC", interval_filter + " ORDER BY updated_at DESC"
        )
        if bounded:
            query = query.replace("'superseded', ", "")
        async with db.execute(query, params) as cursor:
            return await cursor.fetchone()

    def _governed_noop_result(
        self,
        policy: CorrectionPolicyDecision,
        candidate: Dict[str, Any],
    ) -> _AssertionWriteResult:
        assertion_id = policy.target_id or f"blocked:{candidate['claim_fingerprint']}"
        logger.info(
            "L2 assertion candidate governed without current write",
            assertion_id=assertion_id,
            entity_id=candidate["entity_id"],
            trait_name=candidate["trait_name"],
            correction_id=policy.correction_id,
            governance_action=policy.action.value,
        )
        return _AssertionWriteResult(
            assertion_id=assertion_id,
            should_notify=False,
            governance_action=policy.action,
            persisted=False,
            reason_code=policy.action.value,
        )

    async def _load_authoritative_assertion(
        self,
        db: aiosqlite.Connection,
        policy: CorrectionPolicyDecision,
    ) -> Any:
        if not policy.authoritative_target_id:
            raise RuntimeError("Authoritative correction rule has no replacement target")
        async with db.execute(
            "SELECT * FROM tom_trait_assertions WHERE assertion_id = ?",
            (policy.authoritative_target_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None or str(row["status"]) != "stable":
            raise RuntimeError("Authoritative assertion is not current")
        return row

    async def _merge_historical_evidence(
        self,
        db: aiosqlite.Connection,
        *,
        policy: CorrectionPolicyDecision,
        candidate: Dict[str, Any],
        now: float,
    ) -> _AssertionWriteResult:
        if not policy.target_id:
            return self._governed_noop_result(policy, candidate)
        async with db.execute(
            "SELECT * FROM tom_trait_assertions WHERE assertion_id = ?",
            (policy.target_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return self._governed_noop_result(policy, candidate)
        evidence = sorted(
            set(json.loads(row["evidence_events"] or "[]")).union(candidate["evidence_events"])
        )[-max_evidence_event_ids() :]
        valid_to = float(row["valid_to"]) if row["valid_to"] is not None else None
        last_validated_at = max(
            float(row["last_validated_at"]),
            float(candidate["last_validated_at"]),
        )
        if valid_to is not None:
            last_validated_at = min(last_validated_at, valid_to)
        changed = await _update_assertion_if_changed(db, row, {
            "evidence_events": json.dumps(evidence, ensure_ascii=False),
            "first_inferred_at": min(float(row["first_inferred_at"]), float(candidate["first_inferred_at"])),
            "last_validated_at": last_validated_at,
        }, now)
        return _AssertionWriteResult(
            assertion_id=policy.target_id,
            changed=changed,
            should_notify=False,
            governance_action=policy.action,
        )

    async def _merge_existing_assertion(
        self,
        *,
        db: aiosqlite.Connection,
        existing: Any,
        candidate: Dict[str, Any],
        trait_name: str,
        now: float,
    ) -> _AssertionWriteResult:
        merge_context = build_assertion_merge_context(existing, candidate)
        if existing["authority_ref"] and not merge_context.value_changed:
            return await self._merge_authoritative_evidence(
                db,
                existing=existing,
                merge_context=merge_context,
                now=now,
            )
        if merge_context.inferred_conflicts_with_authoritative:
            return await self._shadow_authoritative_conflict(
                db, existing, candidate, trait_name, merge_context, now
            )
        if merge_context.should_update_volatile_in_place:
            return await self._update_volatile_assertion_in_place(
                db, existing, candidate, trait_name, merge_context, now
            )
        if merge_context.value_changed:
            return await self._supersede_assertion(
                db, existing, candidate, trait_name, merge_context, now
            )
        return await self._merge_same_value_assertion(
            db, existing, candidate, trait_name, merge_context, now
        )

    async def _merge_authoritative_evidence(
        self,
        db: aiosqlite.Connection,
        *,
        existing: Any,
        merge_context: AssertionMergeContext,
        now: float,
    ) -> _AssertionWriteResult:
        assertion_id = str(existing["assertion_id"])
        changed = await _update_assertion_if_changed(db, existing, {
            "evidence_events": json.dumps(merge_context.merged_evidence, ensure_ascii=False),
            "first_inferred_at": merge_context.first_inferred_at,
            "last_validated_at": merge_context.last_validated_at,
        }, now)
        return _AssertionWriteResult(assertion_id=assertion_id, should_notify=False, changed=changed)

    async def _insert_new_assertion(
        self,
        *,
        db: aiosqlite.Connection,
        candidate: Dict[str, Any],
        trait_name: str,
        now: float,
        derived_from_observations: bool = False,
    ) -> _AssertionWriteResult:
        """Insert a brand-new assertion row using the shared state machine."""
        evidence_count = len(candidate["evidence_events"])
        validation_state, confidence = _initial_assertion_state(
            candidate,
            trait_name=trait_name,
            evidence_count=await self._count_independent_evidence(candidate["evidence_events"]),
            time_span_hours=(
                _time_span_hours(candidate["first_inferred_at"], candidate["last_validated_at"])
                if derived_from_observations else 0.0
            ),
        )
        assertion_id = f"assert_{uuid.uuid4().hex}"
        await db.execute(
            _INSERT_SQL,
            _assertion_insert_values(
                assertion_id=assertion_id,
                candidate=candidate,
                trait_name=trait_name,
                trait_value=canonicalize_trait_value(candidate["trait_value"]),
                confidence=confidence,
                evidence_events=candidate["evidence_events"],
                validation_state=validation_state,
                first_inferred_at=float(candidate["first_inferred_at"]),
                last_validated_at=float(candidate["last_validated_at"]),
                status="superseded" if candidate.get("valid_to") is not None else validation_state,
                now=now,
            ),
        )
        logger.debug(
            "L2 assertion upserted",
            assertion_id=assertion_id,
            entity_id=candidate["entity_id"],
            trait_name=trait_name,
            validation_state=validation_state,
            confidence=confidence,
            evidence_count=evidence_count,
            action="inserted",
        )
        return _AssertionWriteResult(
            assertion_id=assertion_id,
            triggered_stable=validation_state == "stable",
        )

    async def _shadow_authoritative_conflict(
        self,
        db: aiosqlite.Connection,
        existing: Any,
        candidate: Dict[str, Any],
        trait_name: str,
        merge_context: AssertionMergeContext,
        now: float,
    ) -> _AssertionWriteResult:
        async with db.execute(
            """
            SELECT * FROM tom_trait_assertions
            WHERE slot_key = ? AND scope_key = ? AND claim_fingerprint = ?
              AND status = 'shadow' AND previous_version_id = ?
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (
                candidate["slot_key"],
                candidate["scope_key"],
                candidate["claim_fingerprint"],
                str(existing["assertion_id"]),
            ),
        ) as cursor:
            existing_shadow = await cursor.fetchone()
        if existing_shadow is not None:
            shadow_merge = build_assertion_merge_context(existing_shadow, candidate)
            shadow_id = str(existing_shadow["assertion_id"])
            changed = await _update_assertion_if_changed(db, existing_shadow, {
                "evidence_events": json.dumps(shadow_merge.merged_evidence, ensure_ascii=False),
                "first_inferred_at": shadow_merge.first_inferred_at,
                "last_validated_at": shadow_merge.last_validated_at,
            }, now)
            return _AssertionWriteResult(
                assertion_id=shadow_id,
                changed=changed,
                should_notify=False,
                governance_action=CorrectionPolicyAction.CREATE_SHADOW,
            )
        shadow_id = f"assert_{uuid.uuid4().hex}"
        await db.execute(
            _INSERT_SQL,
            _assertion_insert_values(
                assertion_id=shadow_id,
                candidate=candidate,
                trait_name=trait_name,
                trait_value=merge_context.next_value,
                confidence=compute_confidence(
                    await self._count_independent_evidence(candidate["evidence_events"])
                ),
                evidence_events=candidate["evidence_events"],
                validation_state="shadow",
                first_inferred_at=float(candidate["first_inferred_at"]),
                last_validated_at=float(candidate["last_validated_at"]),
                status="shadow",
                now=now,
                version_root_id=str(existing["version_root_id"] or existing["assertion_id"]),
                previous_version_id=str(existing["assertion_id"]),
            ),
        )
        logger.info(
            "L2 assertion shadowed (inferred vs authoritative conflict)",
            shadow_id=shadow_id,
            authoritative_id=str(existing["assertion_id"]),
            entity_id=candidate["entity_id"],
            trait_name=trait_name,
        )
        return _AssertionWriteResult(
            assertion_id=shadow_id,
            governance_action=CorrectionPolicyAction.CREATE_SHADOW,
        )

    async def _update_volatile_assertion_in_place(
        self,
        db: aiosqlite.Connection,
        existing: Any,
        candidate: Dict[str, Any],
        trait_name: str,
        merge_context: AssertionMergeContext,
        now: float,
    ) -> _AssertionWriteResult:
        contradicted_ceiling = assertion_float_setting(
            "contradicted_confidence_ceiling",
            CONTRADICTED_CONFIDENCE_CEILING,
        )
        confidence = min(
            contradicted_ceiling,
            max(0.15, float(existing["confidence_score"]) * contradicted_ceiling),
        )
        return await self._update_existing_assertion(
            db=db,
            existing=existing,
            candidate=candidate,
            trait_name=trait_name,
            merge_context=merge_context,
            validation_state="contradicted",
            confidence=confidence,
            action="updated_in_place",
            now=now,
        )

    async def _supersede_assertion(
        self,
        db: aiosqlite.Connection,
        existing: Any,
        candidate: Dict[str, Any],
        trait_name: str,
        merge_context: AssertionMergeContext,
        now: float,
    ) -> _AssertionWriteResult:
        new_assertion_id = f"assert_{uuid.uuid4().hex}"
        validation_state, confidence = _merged_assertion_state(
            merge_context=merge_context,
            trait_name=trait_name,
            evidence_count=await self._count_independent_evidence(candidate["evidence_events"]),
            current_state="tentative",
            current_confidence=0.0,
            user_feedback=None,
        )
        await db.execute(
            _SUPERSEDE_ASSERTION_SQL,
            (
                new_assertion_id,
                now,
                now,
                min(
                    (
                        float(existing["valid_to"])
                        if existing["valid_to"] is not None else float("inf")
                    ),
                    float(candidate.get("valid_from") or candidate["first_inferred_at"]),
                ),
                str(existing["assertion_id"]),
            ),
        )
        await self._insert_superseding_assertion(
            db=db,
            assertion_id=new_assertion_id,
            candidate=candidate,
            trait_name=trait_name,
            merge_context=merge_context,
            validation_state=validation_state,
            confidence=confidence,
            now=now,
            version_root_id=str(existing["version_root_id"] or existing["assertion_id"]),
            previous_version_id=str(existing["assertion_id"]),
        )
        logger.info(
            "L2 assertion superseded",
            old_assertion_id=str(existing["assertion_id"]),
            new_assertion_id=new_assertion_id,
            entity_id=candidate["entity_id"],
            trait_name=trait_name,
            evidence_count=len(merge_context.merged_evidence),
            validation_state=validation_state,
        )
        return _AssertionWriteResult(
            assertion_id=new_assertion_id,
            triggered_stable=validation_state == "stable",
        )

    async def _insert_superseding_assertion(
        self,
        *,
        db: aiosqlite.Connection,
        assertion_id: str,
        candidate: Dict[str, Any],
        trait_name: str,
        merge_context: AssertionMergeContext,
        validation_state: str,
        confidence: float,
        now: float,
        version_root_id: str,
        previous_version_id: str,
    ) -> None:
        await db.execute(
            _INSERT_SQL,
            _assertion_insert_values(
                assertion_id=assertion_id,
                candidate=candidate,
                trait_name=trait_name,
                trait_value=merge_context.next_value,
                confidence=confidence,
                evidence_events=merge_context.merged_evidence,
                validation_state=validation_state,
                first_inferred_at=merge_context.first_inferred_at,
                last_validated_at=merge_context.last_validated_at,
                status="superseded" if candidate.get("valid_to") is not None else validation_state,
                now=now,
                version_root_id=version_root_id,
                previous_version_id=previous_version_id,
            ),
        )

    async def _merge_same_value_assertion(
        self,
        db: aiosqlite.Connection,
        existing: Any,
        candidate: Dict[str, Any],
        trait_name: str,
        merge_context: AssertionMergeContext,
        now: float,
    ) -> _AssertionWriteResult:
        lifecycle_candidate = same_value_lifecycle_candidate(existing, candidate)
        identity = str(existing["assertion_id"])
        previous_support = await assertion_evidence_records(db, [identity])
        active = active_assertion_evidence(
            previous_support.get(identity, ()), json.loads(existing["evidence_events"] or "[]")
        )
        complete_ids = sorted(set(active.event_ids).union(candidate["evidence_events"]))
        merge_context.merged_evidence = complete_ids[-max_evidence_event_ids():]
        validation_state, confidence = _merged_assertion_state(
            merge_context=merge_context,
            trait_name=trait_name,
            evidence_count=await self._count_independent_evidence(complete_ids),
            current_state=str(existing["validation_state"] or "tentative"),
            current_confidence=float(existing["confidence_score"]),
            user_feedback=existing["user_feedback"],
        )
        return await self._update_existing_assertion(
            db=db,
            existing=existing,
            candidate=lifecycle_candidate,
            trait_name=trait_name,
            merge_context=merge_context,
            validation_state=validation_state,
            confidence=confidence,
            action="updated",
            now=now,
        )

    async def _update_existing_assertion(
        self,
        *,
        db: aiosqlite.Connection,
        existing: Any,
        candidate: Dict[str, Any],
        trait_name: str,
        merge_context: AssertionMergeContext,
        validation_state: str,
        confidence: float,
        action: str,
        now: float,
    ) -> _AssertionWriteResult:
        assertion_id = str(existing["assertion_id"])
        if merge_context.value_changed:
            # A volatile slot reuses its row ID when the user changes their mind.
            await db.execute(
                "DELETE FROM tom_assertion_evidence_memberships WHERE assertion_id = ?",
                (assertion_id,),
            )
        fields = {name: candidate[name] for name in (
            "slot_key", "claim_fingerprint", "scope_key", "scope_json",
            "target_entity_type", "target_scope", "temporal_scope", "decay_policy",
            "decay_anchor_at", "context_ref_id", "expires_at", "natural_summary",
            "semantic_lineage_key", "target_window_json",
        )}
        fields.update(
            trait_value=merge_context.next_value,
            confidence_score=confidence,
            evidence_events=json.dumps(merge_context.merged_evidence, ensure_ascii=False),
            validation_state=validation_state,
            status="superseded" if candidate.get("valid_to") is not None else validation_state,
            last_validated_at=merge_context.last_validated_at,
            first_inferred_at=merge_context.first_inferred_at,
        )
        changed = await _update_assertion_if_changed(db, existing, fields, now)
        if changed and not merge_context.value_changed and existing["status"] == "superseded":
            await db.execute(
                """UPDATE l2_preference_exclusion_effects SET applied_at = ?
                WHERE target_kind = 'assertion' AND target_id = ?
                  AND effective_at IS ? AND applied_at = ?""",
                (now, assertion_id, existing["valid_to"], existing["updated_at"]),
            )
        logger.debug(
            "L2 assertion upserted",
            assertion_id=assertion_id,
            entity_id=candidate["entity_id"],
            trait_name=trait_name,
            validation_state=validation_state,
            confidence=confidence,
            evidence_count=len(merge_context.merged_evidence),
            action=action,
        )
        return _AssertionWriteResult(
            assertion_id=assertion_id,
            triggered_stable=validation_state == "stable",
            changed=changed,
        )

    async def _refresh_snapshot_after_stable(
        self,
        *,
        candidate: Dict[str, Any],
        trait_name: str,
        result: _AssertionWriteResult,
    ) -> None:
        if not result.triggered_stable:
            return
        try:
            await self._refresh_snapshot(candidate["entity_id"], candidate["entity_type"])
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning(
                "L2 snapshot refresh after stable assertion failed",
                entity_id=candidate["entity_id"],
                trait_name=trait_name,
                error_type=type(exc).__name__,
            )

    async def _notify_assertion_change_after_write(
        self,
        *,
        candidate: Dict[str, Any],
        trait_name: str,
        result: _AssertionWriteResult,
    ) -> None:
        if not result.should_notify:
            return
        try:
            await self._notify_change(
                {
                    "assertion_id": result.assertion_id,
                    "entity_id": candidate["entity_id"],
                    "entity_type": candidate["entity_type"],
                    "trait_family": candidate["trait_family"],
                    "trait_name": trait_name,
                    "trait_value": candidate["trait_value"],
                }
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning(
                "L2 assertion change notification failed",
                assertion_id=result.assertion_id,
                entity_id=candidate["entity_id"],
                trait_name=trait_name,
                error_type=type(exc).__name__,
            )

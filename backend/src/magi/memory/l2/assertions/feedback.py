"""User feedback and correction helpers for the L2 cognition store."""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional, cast

import aiosqlite

from ....core.logger import get_logger
from ....core.sqlite import sqlite_connection_async
from ..batch_models import L2ProjectionLease
from ..chat_changes import ChatChange, record_chat_change
from ..projection.fencing import assert_current_projection_attempt
from ..projection.governance import active_projection_event_predicate
from ..corrections.models import (
    ApplyAssertionCorrectionCommand,
    CorrectionKind,
    CorrectionTargetKind,
)
from ..corrections.repository import MemoryCorrectionRepository
from ..corrections.service import MemoryCorrectionConflictError, MemoryCorrectionService
from ..retrieval.assertions import AssertionQueries
from ..retrieval.shadow_conflicts import ShadowConflictVersion
from ..storage.database import CognitionDatabase
from ..storage.rows import assertion_row_to_dict
from .settings import (
    CONFIDENCE_CEILING,
    USER_CONFIRMED_CONFIDENCE_FLOOR,
    assertion_float_setting,
)
from .snapshots import SnapshotMaterializer

logger = get_logger(__name__)


@dataclass(frozen=True)
class _ShadowConflictContext:
    shadow_id: str
    slot_key: str
    scope_key: str
    entity_id: str
    entity_type: str
    trait_name: str
    trait_value: str
    target_entity_id: str
    current_confidence: float
    now: float


@dataclass(frozen=True)
class _ShadowPromotionResult:
    old_authoritative_id: str | None
    new_confidence: float


class AssertionFeedback:
    """Apply user feedback and user-initiated assertion corrections."""

    def __init__(
        self,
        database: CognitionDatabase,
        *,
        assertions: AssertionQueries,
        snapshots: SnapshotMaterializer,
        notify_change: Callable[[dict[str, Any]], Awaitable[None]],
        wake_jobs: Callable[[], Awaitable[bool]],
        evidence_timestamps: Callable[[list[str]], Awaitable[dict[str, float]]],
    ) -> None:
        self._database = database
        self._assertions = assertions
        self._snapshots = snapshots
        self._notify_change = notify_change
        self._wake_jobs = wake_jobs
        self._evidence_timestamps = evidence_timestamps

    async def resolve_address_reply(
        self, *, pending: ChatChange, event_id: str, accept: bool, leases: list[L2ProjectionLease],
    ) -> None:
        """Retire or accept a suggestion, without turning a joke into a permanent prohibition."""
        row = pending.assertion
        if not row or event_id not in {lease.event_id for lease in leases}:
            return
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            await assert_current_projection_attempt(db, leases)
            async with db.execute(
                f"""SELECT a.* FROM tom_trait_assertions a
                    JOIN l2_chat_changes c ON a.assertion_id = c.assertion_id
                    WHERE c.event_id = ? AND c.change_id = ? AND c.dismissed_at IS NULL
                      AND c.action = 'suggest' AND a.assertion_id = ? AND a.updated_at = ?
                      AND a.trait_name = 'communication.address.preferred' AND a.status = 'tentative'
                      AND a.user_feedback IS NULL AND a.valid_to IS NULL AND a.expires_at IS NULL
                      AND {active_projection_event_predicate('c.event_id')}""",
                (pending.event_id, pending.change_id, row["assertion_id"], row["updated_at"]),
            ) as cursor:
                current = await cursor.fetchone()
            if current is None:
                return
            now = time.time()
            if accept:
                await _confirm_current(db, current, now)
                await record_chat_change(
                    db, event_id=event_id, assertion_id=row["assertion_id"],
                    previous_assertion_id=None, action="set", now=now,
                )
            else:
                await db.execute(
                    "UPDATE tom_trait_assertions SET status = 'archived', updated_at = ? WHERE assertion_id = ?",
                    (now, row["assertion_id"]),
                )
            await db.commit()
        result = await self._assertions.get_tom_assertion(assertion_id=row["assertion_id"])
        await _notify_feedback_assertion_changed(self._notify_change, result)

    async def apply_user_feedback(
        self,
        *,
        assertion_id: str,
        feedback: str,
        audit_event_id: str | None = None,
        expected_updated_at: float | None = None,
    ) -> Optional[Dict[str, Any]]:
        """Apply user confirmation or rejection to an assertion."""
        if feedback not in {"confirmed", "rejected"}:
            raise ValueError(f"Invalid feedback value: {feedback!r}")

        await self._database.initialize()
        existing_assertion = await self._assertions.get_tom_assertion(assertion_id=assertion_id)
        if existing_assertion is None:
            return None
        if expected_updated_at is not None and existing_assertion["updated_at"] != expected_updated_at:
            raise MemoryCorrectionConflictError("The assertion has changed")
        if expected_updated_at is not None:
            _ensure_decision_time(existing_assertion, time.time())
        if feedback == "rejected":
            if existing_assertion.get("status") == "user_rejected":
                return existing_assertion
            correction_result = await self.apply_assertion_correction(
                assertion_id=assertion_id,
                request_id=f"feedback_{uuid.uuid4().hex}",
                actor_id="local_user",
                correction_kind=CorrectionKind.RECORD_ERROR,
                audit_event_id=audit_event_id,
                expected_updated_at=expected_updated_at,
            )
            if correction_result is None:
                return None
            return await self._assertions.get_tom_assertion(assertion_id=assertion_id)

        if existing_assertion.get("user_feedback") == "confirmed" and existing_assertion.get(
            "status"
        ) not in {
            "archived",
            "expired",
            "superseded",
            "user_rejected",
        }:
            return existing_assertion

        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            now = time.time()
            async with db.execute(
                "SELECT * FROM tom_trait_assertions WHERE assertion_id = ?",
                (assertion_id,),
            ) as cursor:
                existing = await cursor.fetchone()

            if existing is None:
                return None
            if expected_updated_at is not None and existing["updated_at"] != expected_updated_at:
                raise MemoryCorrectionConflictError("The assertion has changed")

            _ensure_decision_time(existing, now)
            current_confidence = float(existing["confidence_score"])
            current_state = str(existing["validation_state"])
            if str(existing["status"]) in {
                "shadow",
                "invalidated",
                "archived",
                "expired",
                "superseded",
                "user_rejected",
            }:
                raise MemoryCorrectionConflictError(
                    "Inactive assertions must be restored through correction history"
                )

            new_state, new_confidence = await _confirm_current(db, existing, now)
            await db.commit()

        logger.info(
            "L2 user feedback applied",
            assertion_id=assertion_id,
            feedback=feedback,
            old_confidence=current_confidence,
            new_confidence=new_confidence,
            old_state=current_state,
            new_state=new_state,
        )
        result = await self._assertions.get_tom_assertion(assertion_id=assertion_id)
        await _notify_feedback_assertion_changed(self._notify_change, result)
        return result

    async def apply_assertion_correction(
        self,
        *,
        assertion_id: str,
        request_id: str,
        actor_id: str,
        correction_kind: CorrectionKind | str,
        replacement_value: str | None = None,
        reason: str | None = None,
        effective_at: float | None = None,
        scope: Dict[str, Any] | None = None,
        source_event_id: str | None = None,
        audit_event_id: str | None = None,
        expected_updated_at: float | None = None,
        conflict_version: ShadowConflictVersion | None = None,
    ) -> Optional[Dict[str, Any]]:
        """Apply one governed assertion correction and return its current claim."""
        await self._database.initialize()
        source_event_timestamps = (
            await self._evidence_timestamps([source_event_id])
            if source_event_id is not None
            else {}
        )
        source_event_observed_at = (
            source_event_timestamps.get(source_event_id)
            if source_event_id is not None
            else None
        )
        service = MemoryCorrectionService(self._database.db_path)
        result = await service.apply_assertion_correction(
            ApplyAssertionCorrectionCommand(
                assertion_id=assertion_id,
                request_id=request_id,
                actor_id=actor_id,
                correction_kind=CorrectionKind(correction_kind),
                replacement_value=replacement_value,
                reason=reason,
                effective_at=effective_at,
                scope=scope,
                source_event_id=source_event_id,
                source_event_observed_at=source_event_observed_at,
                audit_event_id=audit_event_id,
                expected_updated_at=expected_updated_at,
            ),
            conflict_version=conflict_version,
        )
        if result is None:
            return None
        await self._wake_jobs()
        current_assertion = (
            assertion_row_to_dict(result.current_claim)
            if result.current_claim is not None
            else None
        )
        if result.subject_revision is not None:
            await _notify_feedback_assertion_changed(self._notify_change, current_assertion)
        logger.info(
            "L2 assertion correction applied",
            correction_id=result.correction.correction_id,
            assertion_id=assertion_id,
            replacement_assertion_id=result.correction.replacement_target_id,
            correction_kind=result.correction.correction_kind.value,
            created=result.created,
        )
        return {
            "correction": asdict(result.correction),
            "current_assertion": current_assertion,
            "subject_revision": result.subject_revision,
            "created": result.created,
        }

    async def revert_assertion_correction(
        self,
        *,
        correction_id: str,
        request_id: str,
        actor_id: str = "local_user",
    ) -> Optional[Dict[str, Any]]:
        """Revert one correction and return the restored current assertion."""
        await self._database.initialize()
        result = await MemoryCorrectionService(self._database.db_path).revert_assertion_correction(
            correction_id=correction_id,
            request_id=request_id,
            actor_id=actor_id,
        )
        if result is None:
            return None
        await self._wake_jobs()
        current_assertion = (
            assertion_row_to_dict(result.current_claim)
            if result.current_claim is not None
            else None
        )
        if result.subject_revision is not None:
            await _notify_feedback_assertion_changed(self._notify_change, current_assertion)
        return {
            "correction": asdict(result.correction),
            "current_assertion": current_assertion,
            "subject_revision": result.subject_revision,
            "created": result.created,
        }

    async def get_assertion_correction_history(
        self,
        *,
        slot_key: str,
    ) -> Dict[str, Any]:
        """Return assertion versions and user corrections for one logical slot."""
        await self._database.initialize()
        history = await MemoryCorrectionService(self._database.db_path).get_assertion_history(
            slot_key_value=slot_key
        )
        assertions: list[Dict[str, Any]] = []
        for row in history["assertions"]:
            assertion = await self._assertions.get_tom_assertion(assertion_id=str(row["assertion_id"]))
            if assertion is not None:
                assertions.append(assertion)
        return {
            "assertions": assertions,
            "corrections": [asdict(item) for item in history["corrections"]],
        }

    async def list_assertion_corrections(
        self,
        *,
        assertion_id: str,
        limit: int = 100,
    ) -> list[Dict[str, Any]]:
        """List corrections originally applied to one assertion version."""
        await self._database.initialize()
        corrections = await MemoryCorrectionRepository(self._database.db_path).list_for_target(
            target_kind=CorrectionTargetKind.ASSERTION,
            target_id=assertion_id,
            limit=limit,
        )
        return [asdict(item) for item in corrections]

    async def resolve_shadow_conflict(
        self,
        *,
        shadow_id: str,
        action: str,
        expected_authoritative_id: str | None = None,
        expected_shadow_updated_at: float | None = None,
        expected_authoritative_updated_at: float | None = None,
    ) -> Optional[Dict[str, Any]]:
        """Resolve a profile conflict represented by a shadow assertion.

        action == "reject": discard the shadow (status -> user_rejected); the
            authoritative row is untouched.
        action == "confirm": promote the shadow to the active, user-confirmed value
            and supersede the prior authoritative row on the same key.

        Returns the resulting assertion dict (the kept/promoted row), or None if the
        shadow_id doesn't exist or isn't a shadow.
        """
        if action not in {"confirm", "reject"}:
            raise ValueError(f"Invalid action value: {action!r}")

        await self._database.initialize()

        shadow_row = await _load_assertion_row(self._database.db_path, shadow_id)
        if shadow_row is None or str(shadow_row["status"]) != "shadow":
            if any(value is not None for value in (
                expected_authoritative_id, expected_shadow_updated_at, expected_authoritative_updated_at,
            )):
                raise MemoryCorrectionConflictError("The profile conflict has changed")
            return None

        context = _build_shadow_conflict_context(shadow_id, shadow_row)
        authoritative_row = await _load_current_authoritative_row(self._database.db_path, context)
        if authoritative_row is None:
            raise MemoryCorrectionConflictError("The profile conflict is no longer current")
        version = ShadowConflictVersion(
            shadow_id=shadow_id,
            authoritative_id=str(authoritative_row["assertion_id"]),
            shadow_updated_at=float(shadow_row["updated_at"]),
            authoritative_updated_at=float(authoritative_row["updated_at"]),
        )
        if any(expected is not None and expected != actual for expected, actual in (
            (expected_authoritative_id, version.authoritative_id),
            (expected_shadow_updated_at, version.shadow_updated_at),
            (expected_authoritative_updated_at, version.authoritative_updated_at),
        )):
            raise MemoryCorrectionConflictError("The profile conflict has changed")
        if action == "reject":
            await self.apply_assertion_correction(
                assertion_id=shadow_id,
                request_id=f"shadow_rejection_{uuid.uuid4().hex}",
                actor_id="local_user",
                correction_kind=CorrectionKind.RECORD_ERROR,
                conflict_version=version,
            )
            return await self._assertions.get_tom_assertion(assertion_id=shadow_id)

        if authoritative_row["authority_ref"]:
            correction_result = await self.apply_assertion_correction(
                assertion_id=str(authoritative_row["assertion_id"]),
                request_id=f"shadow_confirmation_{uuid.uuid4().hex}",
                actor_id="local_user",
                correction_kind=CorrectionKind.SITUATION_CHANGED,
                effective_at=context.now,
                replacement_value=context.trait_value,
                reason="User confirmed the current value",
                conflict_version=version,
            )
            if correction_result is None or correction_result["current_assertion"] is None:
                return None
            replacement = cast(Dict[str, Any], correction_result["current_assertion"])
            await _refresh_snapshot_after_shadow_confirmation(self._snapshots, context)
            return replacement

        promotion = await _confirm_shadow_conflict(self._database.db_path, context, version)

        logger.info(
            "L2 shadow conflict confirmed: shadow promoted to authoritative",
            shadow_id=shadow_id,
            old_authoritative_id=promotion.old_authoritative_id,
            entity_id=context.entity_id,
            entity_type=context.entity_type,
            trait_name=context.trait_name,
            new_confidence=promotion.new_confidence,
        )

        await _refresh_snapshot_after_shadow_confirmation(self._snapshots, context)

        result = await self._assertions.get_tom_assertion(assertion_id=shadow_id)
        await _notify_feedback_assertion_changed(self._notify_change, result)
        return result


def _ensure_decision_time(row: aiosqlite.Row | dict[str, Any], now: float) -> None:
    if (
        (row["expires_at"] is not None and row["expires_at"] <= now)
        or (row["valid_to"] is not None and row["valid_to"] <= now)
        or (row["valid_from"] is not None and row["valid_from"] > now)
    ):
        raise MemoryCorrectionConflictError("The assertion is outside its effective period")


async def _confirm_current(
    db: aiosqlite.Connection, existing: aiosqlite.Row, now: float,
) -> tuple[str, float]:
    assertion_id = existing["assertion_id"]
    current_confidence = float(existing["confidence_score"])
    current_state = str(existing["validation_state"])
    confidence_ceiling = assertion_float_setting(
        "confidence_ceiling",
        CONFIDENCE_CEILING,
    )
    new_confidence = max(
        min(confidence_ceiling, current_confidence + 0.20),
        assertion_float_setting(
            "user_confirmed_confidence_floor",
            USER_CONFIRMED_CONFIDENCE_FLOOR,
        ),
    )
    new_state = "stable" if current_state != "contradicted" else current_state

    await db.execute(
        """
        UPDATE tom_trait_assertions
        SET user_feedback = ?, user_feedback_at = ?,
            confidence_score = ?, validation_state = ?, status = ?, updated_at = ?
        WHERE assertion_id = ?
        """,
        ("confirmed", now, new_confidence, new_state, new_state, now, assertion_id),
    )
    return new_state, new_confidence


async def _notify_feedback_assertion_changed(
    notify_change: Callable[[dict[str, Any]], Awaitable[None]],
    assertion: Dict[str, Any] | None,
) -> None:
    if assertion is None:
        return
    try:
        await notify_change(assertion)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(
            "L2 feedback assertion change notification failed",
            assertion_id=str(assertion.get("assertion_id", "")),
            entity_id=str(assertion.get("entity_id", "")),
            trait_name=str(assertion.get("trait_name", "")),
            error_type=type(exc).__name__,
        )


async def _load_assertion_row(
    db_path: str,
    assertion_id: str,
) -> aiosqlite.Row | None:
    async with sqlite_connection_async(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM tom_trait_assertions WHERE assertion_id = ?",
            (assertion_id,),
        ) as cursor:
            return await cursor.fetchone()


def _build_shadow_conflict_context(
    shadow_id: str,
    shadow_row: aiosqlite.Row,
) -> _ShadowConflictContext:
    return _ShadowConflictContext(
        shadow_id=shadow_id,
        slot_key=str(shadow_row["slot_key"] or ""),
        scope_key=str(shadow_row["scope_key"] or "global"),
        entity_id=str(shadow_row["entity_id"]),
        entity_type=str(shadow_row["entity_type"]),
        trait_name=str(shadow_row["trait_name"]),
        trait_value=str(shadow_row["trait_value"]),
        target_entity_id=str(shadow_row["target_entity_id"] or ""),
        current_confidence=float(shadow_row["confidence_score"]),
        now=time.time(),
    )


async def _load_current_authoritative_row(
    db_path: str,
    context: _ShadowConflictContext,
) -> aiosqlite.Row | None:
    async with sqlite_connection_async(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT * FROM tom_trait_assertions
            WHERE slot_key = ? AND scope_key = ?
              AND status NOT IN ('superseded', 'archived', 'expired', 'user_rejected', 'shadow')
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (
                context.slot_key,
                context.scope_key,
            ),
        ) as cursor:
            return await cursor.fetchone()


async def _confirm_shadow_conflict(
    db_path: str,
    context: _ShadowConflictContext,
    version: ShadowConflictVersion,
) -> _ShadowPromotionResult:
    async with sqlite_connection_async(db_path) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        try:
            if not await version.is_current(db, now=time.time()):
                raise MemoryCorrectionConflictError("The profile conflict has changed")
            old_authoritative_id = version.authoritative_id
            await db.execute(
                """
                UPDATE tom_trait_assertions
                SET status = 'superseded', superseded_by = ?, superseded_at = ?, valid_to = ?, updated_at = ?
                WHERE assertion_id = ?
                """,
                (context.shadow_id, context.now, context.now, context.now, old_authoritative_id),
            )
            new_confidence = await _promote_shadow_assertion(db, context)
            await db.commit()
        except Exception:
            await db.rollback()
            raise
    return _ShadowPromotionResult(
        old_authoritative_id=old_authoritative_id,
        new_confidence=new_confidence,
    )


async def _promote_shadow_assertion(
    db: aiosqlite.Connection,
    context: _ShadowConflictContext,
) -> float:
    new_confidence = _confirmed_shadow_confidence(context.current_confidence)
    await db.execute(
        """
        UPDATE tom_trait_assertions
        SET status = 'stable', valid_from = ?,
            validation_state = 'stable',
            user_feedback = 'confirmed',
            user_feedback_at = ?,
            confidence_score = ?,
            updated_at = ?
        WHERE assertion_id = ?
        """,
        (
            context.now,
            context.now,
            new_confidence,
            context.now,
            context.shadow_id,
        ),
    )
    return new_confidence


def _confirmed_shadow_confidence(current_confidence: float) -> float:
    confidence_ceiling = assertion_float_setting(
        "confidence_ceiling",
        CONFIDENCE_CEILING,
    )
    return max(
        min(confidence_ceiling, current_confidence + 0.20),
        assertion_float_setting(
            "user_confirmed_confidence_floor",
            USER_CONFIRMED_CONFIDENCE_FLOOR,
        ),
    )


async def _refresh_snapshot_after_shadow_confirmation(
    snapshots: SnapshotMaterializer,
    context: _ShadowConflictContext,
) -> None:
    try:
        await snapshots.refresh_entity_snapshot(
            entity_id=context.entity_id,
            entity_type=context.entity_type,
        )
    except Exception as exc:
        logger.warning(
            "L2 snapshot refresh after shadow confirmation failed",
            shadow_id=context.shadow_id,
            entity_id=context.entity_id,
            error_type=type(exc).__name__,
        )

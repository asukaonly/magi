"""Process leased conversation batches and settle each derived effect."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from typing import Any

from magi.events.reply_feedback import MAX_FEEDBACK_LENGTH, is_local_reply_critique
from magi.core.logger import get_logger
from magi.core.sqlite import sqlite_connection_async
from magi.llm.background_budget import BackgroundBudgetExceededError
from magi.memory.chat_turn_links import ExchangeVerifier
from magi.memory.l0.attention_update_scheduler import (
    AcceptedL0AttentionTurn,
    AttentionBatch,
)
from magi.memory.l0.contracts import belongs_to_persona
from magi.memory.l0.working.source_forgetting import (
    forgotten_attention_source_references,
    forgotten_attention_turn_cutoffs,
)
from magi.memory.post_turn_contracts import PostTurnBatchLease, PostTurnLeaseLost, PostTurnOutbox
from magi.memory.post_turn_history import PostTurnHistory, load_post_turn_history
from magi.memory.source_event_governance import (
    chat_session_source_reference,
    latest_post_turn_forget_cutoff,
)
from magi.personality.feature_flags import get_personality_feature_flags
from magi.personality.interaction_analyzer import InteractionAnalysis
from magi.personality.interaction_batch_analyzer import (
    BatchInteractionAnalysis,
    analyze_interaction_batch,
)
from magi.personality.interaction_observation_router import (
    apply_interaction_observations,
)
from magi.personality.interaction_persistence import (
    decode_interaction_analysis,
    encode_interaction_analysis,
)
from magi.personality.session_state import SessionStateOutcome

from .post_turn_attention import PostTurnAttention
from .post_turn_outcomes import (
    AcceptedConversationOutcome,
    InteractionRequest,
    finite_positive_timestamp,
)

logger = get_logger(__name__)
_MAX_CONCURRENT_ANALYSES = 2


def _eligible_learning_pairs(
    batch: AttentionBatch, outcomes: tuple[AcceptedConversationOutcome, ...], lease: PostTurnBatchLease,
) -> tuple[tuple[AcceptedL0AttentionTurn, AcceptedConversationOutcome], ...]:
    """Apply the accepted learning ceiling before model input and frozen-analysis replay."""
    receipts = {item.outcome_id: item for item in lease.reply_feedback}
    pairs = []
    for turn, outcome in zip(batch, outcomes, strict=True):
        receipt = receipts.get(outcome.outcome_id)
        if receipt is not None:
            # User-wide communication instructions have one owner: governed L2.
            # A local critique cannot become an attention constraint or change trust.
            if (
                receipt.scope != "relationship" or not lease.persona_id or not receipt.message_id
                or outcome.task_id or outcome.incoming_fact_kind != "user_message"
                or not 0 < len(outcome.user_message.strip()) <= MAX_FEEDBACK_LENGTH
            ):
                continue
            turn = replace(turn, relationship_feedback=True)
            outcome = replace(
                outcome, relationship_feedback=True,
                source_message_ids=(*outcome.source_message_ids, receipt.message_id),
            )
        elif outcome.incoming_fact_kind == "user_message" and is_local_reply_critique(outcome.user_message):
            continue
        pairs.append((turn, outcome))
    return tuple(pairs)


class PostTurnBatchProcessor:
    def __init__(
        self,
        *,
        unified_memory: Any,
        self_memory: Any,
        outbox: PostTurnOutbox,
        outcomes: dict[str, AcceptedConversationOutcome],
        session_guard: Callable[[str], AbstractAsyncContextManager[None]],
        memory_epoch_matches: Callable[[int], bool],
        outcome_is_revoked: Callable[[AcceptedConversationOutcome], bool],
        attention: PostTurnAttention,
        verify_exchange: ExchangeVerifier | None,
    ) -> None:
        self._unified_memory = unified_memory
        self._self_memory = self_memory
        self._outbox = outbox
        self._outcomes = outcomes
        self._session_guard = session_guard
        self._memory_epoch_matches = memory_epoch_matches
        self._outcome_is_revoked = outcome_is_revoked
        self._attention = attention
        self._verify_exchange = verify_exchange
        self._analysis_semaphore = asyncio.Semaphore(_MAX_CONCURRENT_ANALYSES)

    async def process_batch(self, batch: AttentionBatch) -> bool:
        if not batch:
            return True
        outcomes = tuple(
            self._outcomes.get(turn.turn_id)
            for turn in batch
        )
        if any(outcome is None for outcome in outcomes):
            logger.warning(
                "Accepted outcome metadata disappeared before analysis",
                session_id=batch[0].session_id,
            )
            return True
        typed_outcomes = tuple(
            outcome for outcome in outcomes if outcome is not None
        )
        session_id = typed_outcomes[0].session_id
        if any(outcome.session_id != session_id for outcome in typed_outcomes):
            logger.error("Shared post-turn batch mixed multiple sessions")
            return True

        lease = await self._outbox.claim_post_turn_batch(tuple(item.outcome_id for item in typed_outcomes))
        if lease is None:
            return False
        typed_outcomes = tuple(replace(outcome, persona_id=lease.persona_id) for outcome in typed_outcomes)
        batch = tuple(replace(turn, persona_id=lease.persona_id) for turn in batch)
        heartbeat = asyncio.create_task(self._renew_batch_lease(lease))
        processing = asyncio.create_task(self._process_serialized_batch(batch, typed_outcomes, lease=lease))
        try:
            done, _ = await asyncio.wait((heartbeat, processing), return_when=asyncio.FIRST_COMPLETED)
            if heartbeat in done:
                await heartbeat
                raise PostTurnLeaseLost("Post-turn lease renewal stopped")
            succeeded = await processing
            settled = await self._outbox.finish_post_turn_batch(lease, error=None if succeeded else "AnalysisUnavailableOrRevisionConflict")
            return bool(succeeded and settled)
        except PostTurnLeaseLost:
            return False
        except BackgroundBudgetExceededError as exc:
            await self._outbox.finish_post_turn_batch(
                lease,
                error=type(exc).__name__,
                defer_until_ms=math.ceil(exc.decision.reset_at * 1000),
            )
            return False
        except asyncio.CancelledError:
            processing.cancel()
            await asyncio.gather(processing, return_exceptions=True)
            await self._outbox.finish_post_turn_batch(lease, error="ProcessingInterrupted")
            raise
        except Exception as exc:
            processing.cancel()
            await asyncio.gather(processing, return_exceptions=True)
            await self._outbox.finish_post_turn_batch(lease, error=type(exc).__name__)
            logger.exception("Post-turn batch retained after processing failure", batch_id=lease.batch_id)
            return False
        finally:
            heartbeat.cancel()
            processing.cancel()
            await asyncio.gather(heartbeat, processing, return_exceptions=True)

    async def _renew_batch_lease(self, lease: PostTurnBatchLease) -> None:
        while True:
            await asyncio.sleep(60)
            await self._outbox.ensure_post_turn_lease(lease)

    async def _process_serialized_batch(
        self,
        batch: AttentionBatch,
        outcomes: tuple[AcceptedConversationOutcome, ...],
        *,
        lease: PostTurnBatchLease,
    ) -> bool:
        expected_epoch: int | None = None
        active_pairs = _eligible_learning_pairs(batch, outcomes, lease)
        if not active_pairs:
            return True
        if self._unified_memory is not None:
            expected_epoch = int(self._unified_memory.memory_operation_epoch())
            active_pairs = tuple(
                pair for pair in active_pairs if int(pair[1].epoch) == expected_epoch
            )
            if not active_pairs:
                return True
        active_pairs = await self._exclude_forgotten_source_pairs(active_pairs)
        if not active_pairs:
            return True

        features = get_personality_feature_flags()
        personality_enabled = bool(
            features.state_memory_enabled or features.state_transition_enabled
        )
        l0_store = getattr(self._unified_memory, "l0", None)
        if l0_store is None and not personality_enabled:
            return True

        session_id = active_pairs[0][1].session_id
        snapshot: dict[str, Any] = (
            await l0_store.get_attention_snapshot(session_id)
            if l0_store is not None
            else {"revision": 0, "items": []}
        )
        forget_cutoff_at = finite_positive_timestamp(
            snapshot.get("forget_cutoff_at")
        )
        if forget_cutoff_at is not None:
            active_pairs = tuple(
                pair
                for pair in active_pairs
                if float(pair[1].accepted_at) > forget_cutoff_at
            )
            if not active_pairs:
                return True

        active_batch = tuple(pair[0] for pair in active_pairs)
        active_outcomes = tuple(pair[1] for pair in active_pairs)
        milestone_conditions = await self._load_milestone_conditions(features, persona_id=active_outcomes[0].persona_id)
        current_attention = [item for item in snapshot.get("items") or []
                             if belongs_to_persona(item, active_outcomes[0].persona_id)]
        analysis: BatchInteractionAnalysis | None
        if lease.analysis is not None:
            analysis = decode_interaction_analysis(lease.analysis, batch=active_batch)
            milestone_conditions = lease.analysis.get("milestone_conditions")
            if (
                l0_store is not None and "l0" not in lease.settled
                and int(lease.analysis.get("attention_revision") or 0) != int(snapshot.get("revision") or 0)
                and len(await l0_store.processed_attention_outcomes(lease.outcome_ids)) != len(lease.outcome_ids)
            ):
                async with self._analysis_semaphore:
                    refreshed = await analyze_interaction_batch(
                        active_batch, current_attention=current_attention, milestone_conditions=milestone_conditions,
                    )
                if refreshed is None:
                    return False
                analysis = replace(analysis, attention_actions=refreshed.attention_actions)
                refreshed_payload = encode_interaction_analysis(analysis, snapshot=snapshot)
                refreshed_payload["milestone_conditions"] = milestone_conditions
                await self._outbox.replace_post_turn_attention(lease, refreshed_payload)
        else:
            async with self._analysis_semaphore:
                history = await self._history_for_analysis(active_outcomes, cutoff=forget_cutoff_at)
                analysis = await analyze_interaction_batch(
                    active_batch, current_attention=current_attention,
                    milestone_conditions=milestone_conditions, history=history,
                )
        if analysis is None:
            return False
        await self._outbox.ensure_post_turn_lease(lease)
        if lease.analysis is None:
            payload = encode_interaction_analysis(analysis, snapshot=snapshot)
            payload["milestone_conditions"] = milestone_conditions
            await self._outbox.save_post_turn_analysis(lease, payload)

        if self._unified_memory is None:
            still_active = await self._exclude_forgotten_source_pairs(
                tuple(zip(active_batch, active_outcomes, strict=True))
            )
            if len(still_active) != len(active_pairs):
                return not still_active
            async with self._session_guard(session_id):
                return await self._apply_analysis(
                    batch=active_batch,
                    outcomes=active_outcomes,
                    analysis=analysis,
                    l0_store=l0_store,
                    expected_revision=int(snapshot.get("revision") or 0),
                    current_attention=current_attention,
                    personality_enabled=personality_enabled,
                    milestone_conditions=milestone_conditions,
                    expected_epoch=expected_epoch,
                    lease=lease,
                )

        async with self._unified_memory.memory_operation_guard():
            async with self._session_guard(session_id):
                if (
                    expected_epoch is None
                    or int(self._unified_memory.memory_operation_epoch()) != expected_epoch
                ):
                    return True
                active_pairs = await self._exclude_forgotten_source_pairs(
                    tuple(zip(active_batch, active_outcomes, strict=True))
                )
                if len(active_pairs) != len(active_batch):
                    return not active_pairs
                return await self._apply_analysis(
                    batch=tuple(pair[0] for pair in active_pairs),
                    outcomes=tuple(pair[1] for pair in active_pairs),
                    analysis=analysis,
                    l0_store=l0_store,
                    expected_revision=int(snapshot.get("revision") or 0),
                    current_attention=current_attention,
                    personality_enabled=personality_enabled,
                    milestone_conditions=milestone_conditions,
                    expected_epoch=expected_epoch,
                    lease=lease,
                )

    async def _apply_analysis(
        self,
        *,
        batch: AttentionBatch,
        outcomes: tuple[AcceptedConversationOutcome, ...],
        analysis: BatchInteractionAnalysis,
        l0_store: Any,
        expected_revision: int,
        current_attention: list[dict[str, Any]],
        personality_enabled: bool,
        milestone_conditions: dict[str, str] | None,
        expected_epoch: int | None,
        lease: PostTurnBatchLease,
    ) -> bool:
        active_outcome_ids = await self._active_conversation_outcome_ids(
            outcomes,
            expected_epoch=expected_epoch,
        )
        if len(active_outcome_ids) != len(outcomes):
            return not active_outcome_ids
        outcome_by_id = {outcome.outcome_id: outcome for outcome in outcomes}
        await self._outbox.ensure_post_turn_lease(lease)
        if (
            lease.analysis is None
            and lease.attempt_count == 1
            and analysis.interactive_turn_id == outcomes[-1].outcome_id
        ):
            await self._expedite_chat_projection(outcomes[-1])
        if l0_store is not None:
            processed = await l0_store.processed_attention_outcomes(lease.outcome_ids)
            outcome_by_id = {key: value for key, value in outcome_by_id.items() if key not in processed}
        private = {item.outcome_id for item in outcomes if item.relationship_feedback}
        actions = self._attention.bind_actions(
            tuple(action for action in analysis.attention_actions if not private.intersection(action.source_turn_ids)),
            outcome_by_id=outcome_by_id,
            current_attention=current_attention,
        )
        if l0_store is not None and "l0" not in lease.settled:
            last_source_turn_id = outcomes[-1].source_turn_id
            updated_snapshot = await l0_store.apply_attention_actions(
                session_id=outcomes[0].session_id,
                user_id=outcomes[0].user_id,
                persona_id=outcomes[0].persona_id,
                actions=actions,
                expected_revision=expected_revision,
                last_processed_turn_id=last_source_turn_id,
                source_texts=(outcome.user_message for outcome in outcomes if not outcome.relationship_feedback),
                source_turn_accepted_at={
                    outcome.source_turn_id: outcome.accepted_at
                    for outcome in outcomes
                },
                outcome_ids=lease.outcome_ids,
            )
            if updated_snapshot is None:
                logger.info(
                    "Retrying shared post-turn analysis after L0 revision changed",
                    session_id=outcomes[0].session_id,
                    first_outcome_id=outcomes[0].outcome_id,
                    last_outcome_id=outcomes[-1].outcome_id,
                    expected_revision=expected_revision,
                )
                return False
            await self._outbox.settle_post_turn_effect(lease, "l0")

        if not personality_enabled:
            await self._settle_links(analysis, outcomes, lease)
            return True
        session_batch = tuple(
            SessionStateOutcome(
                item.outcome_id, item.user_id, item.session_id, item.accepted_at,
                analysis.turn_analyses[item.outcome_id].session_state_shift,
                item.source_turn_id, item.source_message_ids,
            )
            for item in outcomes if item.apply_personality and not item.relationship_feedback
        )
        for outcome in outcomes:
            if (
                not outcome.apply_personality
                or outcome.outcome_id
                not in await self._active_conversation_outcome_ids(
                    (outcome,),
                    expected_epoch=expected_epoch,
                )
            ):
                continue
            request = InteractionRequest(
                outcome_id=outcome.outcome_id,
                user_id=outcome.user_id,
                user_message=outcome.user_message,
                response_text=outcome.assistant_response,
                incoming_fact_kind=outcome.incoming_fact_kind,
                execution_mode=outcome.execution_mode,
                session_id=outcome.session_id,
                source_turn_id=outcome.source_turn_id,
                persona_id=outcome.persona_id,
                source_message_ids=outcome.source_message_ids,
                accepted_at=outcome.accepted_at, relationship_feedback=outcome.relationship_feedback,
            )
            turn_analysis = analysis.turn_analyses[outcome.outcome_id]
            personality_effect = f"personality:{outcome.outcome_id}"
            if not outcome.relationship_feedback and personality_effect not in lease.settled:
                await self._outbox.ensure_post_turn_lease(lease)
                await self._process_personality_turn_outcome(request, turn_analysis, milestone_conditions, session_batch)
                session_batch = ()
                await self._outbox.settle_post_turn_effect(lease, personality_effect)
            if (
                turn_analysis.memory_observations
                and f"observations:{outcome.outcome_id}" not in lease.settled
                and outcome.outcome_id
                in await self._active_conversation_outcome_ids(
                    (outcome,),
                    expected_epoch=expected_epoch,
                )
            ):
                await self._outbox.ensure_post_turn_lease(lease)
                await self._apply_memory_observations(
                    request,
                    turn_analysis.memory_observations,
                    lease=lease,
                )
                await self._outbox.settle_post_turn_effect(lease, f"observations:{outcome.outcome_id}")
        await self._settle_links(analysis, outcomes, lease)
        return True

    async def _settle_links(
        self, analysis: BatchInteractionAnalysis, outcomes: tuple[AcceptedConversationOutcome, ...],
        lease: PostTurnBatchLease,
    ) -> None:
        # Complete primary consumers before attempting this independently replayable index.
        if not analysis.chat_links or "chat_links" in lease.settled:
            return
        await self._outbox.ensure_post_turn_lease(lease)
        # Resolve against the still-live accepted scope, including on replay.
        same_owner = all(self._eligible_chat(item, outcomes[0]) for item in outcomes)
        current = {item.source_turn_id for item in outcomes if not item.relationship_feedback}
        private = {item.source_turn_id for item in outcomes if item.relationship_feedback}
        links = [
            link for link in analysis.chat_links
            if link.source_turn_id in current and link.target_turn_id not in private
        ]
        if same_owner and links and self._unified_memory is not None:
            await self._unified_memory.store_chat_turn_links(
                user_id=outcomes[0].user_id, session_id=outcomes[0].session_id, links=links,
            )
        await self._outbox.settle_post_turn_effect(lease, "chat_links")

    @staticmethod
    def _eligible_chat(item: AcceptedConversationOutcome, first: AcceptedConversationOutcome) -> bool:
        return (
            bool(item.user_id) and item.user_id == first.user_id and item.session_id == first.session_id
            and item.persona_id == first.persona_id
            and item.incoming_fact_kind == "user_message" and item.execution_mode == "agent_run"
            and not item.task_id
        )

    async def _history_for_analysis(
        self, outcomes: tuple[AcceptedConversationOutcome, ...], *, cutoff: float | None,
    ) -> PostTurnHistory | None:
        memory = self._unified_memory
        first = outcomes[0]
        if getattr(memory, "l1", None) is None or not all(self._eligible_chat(item, first) for item in outcomes):
            return None
        try:
            async with memory.memory_operation_guard():
                if memory.memory_operation_epoch() != first.epoch:
                    return None
                return await load_post_turn_history(
                    memory, user_id=first.user_id, session_id=first.session_id,
                    current=tuple(item.source_turn_id for item in outcomes), cutoff=cutoff,
                    persona_id=first.persona_id, verify=self._verify_exchange,
                )
        except Exception as exc:
            # A missing optional reference must not prevent normal attention updates.
            logger.warning("Skipped unavailable L1 post-turn history", error_type=type(exc).__name__)
            return None

    async def _expedite_chat_projection(self, outcome: AcceptedConversationOutcome) -> None:
        """Pass only the accepted chat scope to memory. Scheduling is best effort."""
        if (
            self._unified_memory is None
            or not outcome.user_id
            or outcome.incoming_fact_kind != "user_message"
            or outcome.execution_mode != "agent_run"
            or outcome.task_id
        ):
            return
        try:
            # Source message IDs on a post-turn outcome belong to the assistant.
            await self._unified_memory.expedite_chat_projection(
                user_id=outcome.user_id,
                session_id=outcome.session_id,
                turn_id=outcome.source_turn_id,
            )
        except Exception as exc:
            # Never replay the shared analysis for a missed scheduling opportunity.
            logger.warning("Chat projection hint failed", error_type=type(exc).__name__)

    async def _load_milestone_conditions(
        self,
        features: Any,
        *,
        persona_id: str | None = None,
    ) -> dict[str, str] | None:
        if self._self_memory is None or not features.state_memory_enabled:
            return None
        try:
            if persona_id is not None and persona_id != getattr(self._self_memory, "persona_id", None):
                from magi.personality.persona_repository import PersonaRepository

                config = (await PersonaRepository().get(persona_id)).config
            else:
                config = await self._self_memory.get_core_personality()
            turning_point = config.growth_source.closeness_growth.turning_point.strip()
        except Exception:
            return None
        if not turning_point:
            return None
        return {"closeness_turning_point": turning_point}

    async def _process_personality_turn_outcome(
        self,
        request: InteractionRequest,
        analysis: InteractionAnalysis,
        milestone_conditions: dict[str, str] | None,
        session_batch: tuple[SessionStateOutcome, ...],
    ) -> bool:
        if self._self_memory is None:
            return False
        return bool(
            await self._self_memory.process_turn_outcome(
                outcome_id=request.outcome_id,
                persona_id=request.persona_id,
                user_id=request.user_id,
                analysis=analysis,
                milestone_conditions=milestone_conditions,
                session_id=request.session_id,
                accepted_at=request.accepted_at,
                source_turn_id=request.source_turn_id, source_event_ids=request.source_message_ids,
                session_batch=session_batch,
            )
        )

    async def _apply_memory_observations(
        self,
        request: InteractionRequest,
        observations: list[Any],
        *,
        lease: PostTurnBatchLease,
    ) -> bool:
        if request.incoming_fact_kind != "user_message":
            # Worker updates cannot authorize a relationship change or task default.
            observations = [item for item in observations
                            if not item.is_shared_norm and item.kind != "task_preference"]
        return bool(
            await apply_interaction_observations(
                outcome_id=request.outcome_id,
                observations=observations,
                user_id=request.user_id,
                user_message=request.user_message,
                unified_memory=self._unified_memory,
                self_memory=self._self_memory,
                persona_id=request.persona_id,
                session_id=request.session_id,
                turn_id=request.source_turn_id,
                source_event_ids=request.source_message_ids, accepted_at=request.accepted_at,
                relationship_feedback=request.relationship_feedback,
                before_effect=lambda: self._outbox.ensure_post_turn_lease(lease),
            )
        )

    async def _exclude_forgotten_source_pairs(
        self,
        pairs: tuple[
            tuple[AcceptedL0AttentionTurn, AcceptedConversationOutcome],
            ...,
        ],
    ) -> tuple[
        tuple[AcceptedL0AttentionTurn, AcceptedConversationOutcome],
        ...,
    ]:
        if not pairs:
            return ()
        active_outcome_ids = await self._active_conversation_outcome_ids(
            tuple(pair[1] for pair in pairs),
            expected_epoch=None,
        )
        return tuple(
            pair for pair in pairs if pair[1].outcome_id in active_outcome_ids
        )

    async def _active_conversation_outcome_ids(
        self,
        outcomes: tuple[AcceptedConversationOutcome, ...],
        *,
        expected_epoch: int | None,
    ) -> set[str]:
        """Return outcomes still allowed by runtime and durable barriers."""

        if expected_epoch is not None and not self._memory_epoch_matches(
            expected_epoch
        ):
            return set()
        outcomes = tuple(
            outcome
            for outcome in outcomes
            if not self._outcome_is_revoked(outcome)
        )
        if not outcomes:
            return set()
        l0_store = getattr(self._unified_memory, "l0", None)
        database_path = str(
            getattr(self._unified_memory, "memory_db_path", "")
            or getattr(l0_store, "checkpoint_db_path", "")
            or ""
        ).strip()
        if not database_path:
            return {outcome.outcome_id for outcome in outcomes}
        source_references = tuple(
            dict.fromkeys(
                reference
                for outcome in outcomes
                for reference in (
                    outcome.source_turn_id,
                    *outcome.source_message_ids,
                    *(
                        (
                            chat_session_source_reference(
                                user_id=outcome.user_id,
                                session_id=outcome.session_id,
                            ),
                        )
                        if outcome.user_id and outcome.session_id
                        else ()
                    ),
                )
                if reference
            )
        )
        async with sqlite_connection_async(database_path) as db:
            permanently_forgotten = await forgotten_attention_source_references(
                db,
                source_references,
            )
            turn_cutoffs = await forgotten_attention_turn_cutoffs(
                db,
                (outcome.source_turn_id for outcome in outcomes),
            )
            global_forget_cutoff = await latest_post_turn_forget_cutoff(db)
        if expected_epoch is not None and not self._memory_epoch_matches(
            expected_epoch
        ):
            return set()
        if (
            not permanently_forgotten
            and not turn_cutoffs
            and global_forget_cutoff <= 0
        ):
            return {outcome.outcome_id for outcome in outcomes}
        return {
            outcome.outcome_id
            for outcome in outcomes
            if not permanently_forgotten.intersection(
                {
                    outcome.source_turn_id,
                    *outcome.source_message_ids,
                    *(
                        (
                            chat_session_source_reference(
                                user_id=outcome.user_id,
                                session_id=outcome.session_id,
                            ),
                        )
                        if outcome.user_id and outcome.session_id
                        else ()
                    ),
                }
            )
            and (
                outcome.source_turn_id not in turn_cutoffs
                or outcome.accepted_at
                > turn_cutoffs[outcome.source_turn_id]
            )
            and outcome.accepted_at > global_forget_cutoff
        }

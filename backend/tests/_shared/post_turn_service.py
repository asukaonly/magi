"""Isolate analysis and governance unit tests from the separately tested durable queue."""

from magi.agent.post_turn_understanding import PostTurnUnderstandingService as DurablePostTurnUnderstandingService
from magi.memory.post_turn_contracts import PostTurnBatchLease


class _InMemoryOutbox:
    def __init__(self):
        self.outcomes = {}

    async def claim_post_turn_batch(self, outcome_ids):
        return PostTurnBatchLease(
            "unit-batch", "unit-token", outcome_ids, 1, None, frozenset(),
            self.outcomes[outcome_ids[0]].persona_id or "", reply_feedback=(),
        )

    async def finish_post_turn_batch(self, lease, **kwargs):
        return True

    async def cancel_post_turn_outcomes(self, **kwargs):
        return 0

    async def ensure_post_turn_lease(self, lease):
        pass

    async def save_post_turn_analysis(self, lease, analysis):
        pass

    async def settle_post_turn_effect(self, lease, effect):
        pass


class PostTurnUnderstandingService(DurablePostTurnUnderstandingService):
    """Exercise analysis with explicit test admission instead of accepted chat rows."""

    def __init__(self, **kwargs):
        outbox = _InMemoryOutbox()
        super().__init__(chat_store=outbox, **kwargs)
        outbox.outcomes = self._outcomes
        l0 = getattr(self._unified_memory, "l0", None)
        if l0 is not None and not hasattr(l0, "processed_attention_outcomes"):
            async def processed_outcomes(outcome_ids):
                return set()
            l0.processed_attention_outcomes = processed_outcomes
        if self._scheduler is not None:
            self._scheduler._max_batch_attempts = 3

"""Consume admitted user inputs at a safe step of one exact live run."""

from __future__ import annotations

import asyncio
from typing import Protocol

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt, ChatMergedInput, ChatRunClaim
from magi.agent.task_agents.handlers.run_contracts import RUN_INPUT_DISPOSITION
from magi.control.run_control import CancellationRaised, RunInputMessage

from .run_store import SessionRunStore


class MergeRunInputs(Protocol):
    async def __call__(
        self, *, claim: ChatRunClaim, inputs: tuple[ChatInputAttempt, ...],
    ) -> tuple[ChatMergedInput, ...] | None: ...


class RunInputQueue:
    """Retain attempts until storage decides ownership. Only committed text can enter the model."""

    def __init__(self, *, run_store: SessionRunStore, claim: ChatRunClaim, merge_inputs: MergeRunInputs) -> None:
        self._run_store = run_store
        self._claim = claim
        self._merge_inputs = merge_inputs
        self._draining = asyncio.Lock()

    def _attempts(self) -> tuple[ChatInputAttempt, ...]:
        return self._run_store.pending_inputs(self._claim)

    def is_empty(self) -> bool:
        return not self._attempts()

    async def drain(self) -> list[RunInputMessage]:
        async with self._draining:
            attempts = self._attempts()
            if not attempts:
                return []
            committed = await self._merge_inputs(claim=self._claim, inputs=attempts)
            if committed is None:
                raise CancellationRaised("root_superseded")
            self._run_store.acknowledge_inputs(self._claim, attempts)
            return [
                RunInputMessage(
                    content=item.content, reason=RUN_INPUT_DISPOSITION,
                    metadata={"turn_id": item.turn.turn_id, "run_id": self._claim.run_id, "revision": self._claim.revision},
                )
                for item in committed
            ]

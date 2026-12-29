"""Consume admitted user inputs at a safe step of one exact live run."""

from __future__ import annotations

import asyncio
from typing import Protocol

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt, ChatMergedInput
from magi.agent.task_agents.handlers.run_contracts import RUN_INPUT_DISPOSITION
from magi.control.run_control import RunInputMessage

from .run_store import SessionRunStore


class MergeRunInputs(Protocol):
    async def __call__(
        self, *, session_id: str, user_id: str, root: ChatInputAttempt, run_id: str,
        run_revision: int, inputs: tuple[ChatInputAttempt, ...],
    ) -> tuple[ChatMergedInput, ...] | None: ...


class RunInputQueue:
    """Retain attempts until storage decides ownership. Only committed text can enter the model."""

    def __init__(
        self, *, run_store: SessionRunStore, session_id: str, user_id: str, root: ChatInputAttempt,
        run_id: str, revision: int, merge_inputs: MergeRunInputs,
    ) -> None:
        self._run_store = run_store
        self._session_id = session_id
        self._user_id = user_id
        self._root = root
        self._run_id = run_id
        self._revision = revision
        self._merge_inputs = merge_inputs
        self._draining = asyncio.Lock()

    def _attempts(self) -> tuple[ChatInputAttempt, ...]:
        active = self._run_store.get_active_run(self._session_id)
        if (
            active is None or active.run_id != self._run_id or active.revision != self._revision
            or active.status != "running" or active.root_turn_id != self._root.turn_id
        ):
            return ()
        return tuple(p.attempt for p in active.pending_turns if p.disposition == RUN_INPUT_DISPOSITION)

    def is_empty(self) -> bool:
        return not self._attempts()

    async def drain(self) -> list[RunInputMessage]:
        async with self._draining:
            attempts = self._attempts()
            if not attempts:
                return []
            committed = await self._merge_inputs(
                session_id=self._session_id, user_id=self._user_id, root=self._root,
                run_id=self._run_id, run_revision=self._revision, inputs=attempts,
            )
            if committed is None or not self._run_store.acknowledge_inputs(
                self._session_id, run_id=self._run_id, revision=self._revision, attempts=attempts,
            ):
                return []
            return [
                RunInputMessage(
                    content=item.content, reason=RUN_INPUT_DISPOSITION,
                    metadata={"turn_id": item.turn.turn_id, "run_id": self._run_id, "revision": self._revision},
                )
                for item in committed
            ]

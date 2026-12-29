"""Session-run completion helpers for chat post-processing."""

from __future__ import annotations

import asyncio
import inspect
from typing import Any, Callable, Protocol, cast

from magi_plugin_sdk.storage_models.chat_input import ChatCancellation, ChatInputAttempt, ChatInputControl
from magi.chat.contracts import ChatTurnRecord
from magi.chat.ports import ChatRepository
from magi.agent.trace import now_wall_ms
from magi.core.logger import get_logger
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext

logger = get_logger(__name__)

_PENDING_INPUT_RELEASE_RETRY_INITIAL_SECONDS = 0.1
_PENDING_INPUT_RELEASE_RETRY_MAX_SECONDS = 5.0


class _SessionPostprocessHostProtocol(Protocol):
    _complete_session_run: Callable[[str, str, int], Any] | None
    _resolve_session_run_status: Callable[[str, str, int], Any] | None
    _release_pending_inputs: Callable[[str, list[Any]], Any] | None
    _unified_memory: Any
    _chat_store: ChatRepository | None
    _background_tasks: set[asyncio.Task[Any]]
    _pending_input_release_retry_keys: set[tuple[str, str, int]]

    async def _trace_closed_turn(self, turn: ChatTurnRecord) -> None: ...

    async def emit_execution_control_notification(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str | None,
        run_id: str | None = None,
        state: str,
        can_cancel: bool = False,
        label: str | None = None,
    ) -> None: ...


class ChatPostprocessSessionMixin:
    """Finalize chat session runs and pending input release."""

    async def _finalize_session_run(self, context: ChatRuntimeContext, *, stopped: bool = False) -> None:
        host = cast(_SessionPostprocessHostProtocol, self)
        if host._complete_session_run is None:
            return
        run_id = str(context.session_run_id or "").strip()
        if not run_id:
            return
        revision = int(context.session_run_revision or 0)
        status = await self._session_run_status(context)
        if host._resolve_session_run_status is not None and status is None:
            return
        if stopped:
            status = "cancelled"
        cancellation_turn_id: str | None = None
        if status in {"cancelling", "cancelled"}:
            active_run = context.active_run
            source = context.planner_fact or context.latest_fact
            if active_run is not None:
                attempt = active_run.root_attempt
            else:
                attempt = source.chat_input_attempt() if source is not None else None
            cancellation_turn_id = attempt.turn_id if attempt is not None else None
            if not cancellation_turn_id or await self.cancel_turn(
                turn_id=cancellation_turn_id, session_id=context.session_id, user_id=context.user_id,
                run_id=run_id, run_revision=revision, expected_attempt=attempt,
                reason=(active_run.cancel_reason if active_run is not None else None) or "user_cancel",
            ) is None:
                status = "completed"
        try:
            completion = host._complete_session_run(
                context.session_id,
                run_id,
                revision,
            )
            if inspect.isawaitable(completion):
                completion = await completion
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Failed to complete chat session run",
                session_id=context.session_id,
                run_id=run_id,
                revision=revision,
                error=str(exc),
            )
            raise
        completed, pending_inputs = self._normalize_run_completion(completion)
        if not completed:
            return
        if status in {"cancelling", "cancelled"}:
            await host.emit_execution_control_notification(
                user_id=context.user_id,
                session_id=context.session_id,
                turn_id=cancellation_turn_id,
                run_id=run_id,
                state="cancelled",
                can_cancel=False,
                label="Run cancelled",
            )
        await self.release_pending_inputs_after_run_completion(
            session_id=context.session_id,
            run_id=run_id,
            revision=revision,
            pending_inputs=pending_inputs,
        )
        if status not in {"cancelling", "cancelled"}:
            await self._notify_memory_session_end(context.session_id)

    @staticmethod
    def _normalize_run_completion(
        completion: Any,
    ) -> tuple[bool, list[Any]]:
        """Normalize the completion callback's result."""

        if isinstance(completion, tuple) and len(completion) == 2:
            completed, pending_inputs = completion
            return bool(completed), list(pending_inputs or [])
        return completion is not False, []

    async def cancel_turn(
        self,
        *,
        turn_id: str,
        session_id: str,
        user_id: str | None,
        run_id: str | None,
        run_revision: int,
        reason: str,
        expected_attempt: ChatInputAttempt | None,
        control: ChatInputControl | None = None,
    ) -> ChatTurnRecord | None:
        """Close exactly one admitted turn, including its delivery and owned context."""
        host = cast(_SessionPostprocessHostProtocol, self)
        store = host._chat_store
        if store is None or not turn_id or not session_id:
            return None
        receipt: ChatCancellation | None = await store.cancel_user_turn_delivery_if_active(
            turn_id=turn_id, expected_session_id=session_id, expected_user_id=user_id,
            run_id=run_id, run_revision=run_revision, reason=reason, updated_at_ms=now_wall_ms(),
            expected_attempt=expected_attempt, control=control,
        )
        if receipt is None:
            return None
        if receipt.control_turn is not None:
            await host._trace_closed_turn(receipt.control_turn)
        if receipt.changed:
            await host._trace_closed_turn(receipt.turn)
        return receipt.turn

    async def _release_pending_user_inputs(
        self,
        *,
        session_id: str,
        pending_inputs: list[Any],
    ) -> bool:
        """Release unconsumed run inputs after durable run completion."""

        host = cast(_SessionPostprocessHostProtocol, self)
        if not pending_inputs:
            return True
        normalized_session_id = str(session_id or "").strip()
        if host._release_pending_inputs is None or not normalized_session_id:
            return False
        try:
            result = host._release_pending_inputs(
                normalized_session_id,
                pending_inputs,
            )
            if inspect.isawaitable(result):
                await result
            return True
        except Exception as exc:
            logger.warning(
                "Failed to release pending user inputs",
                session_id=normalized_session_id,
                error=str(exc),
            )
            return False

    async def release_pending_inputs_after_run_completion(
        self,
        *,
        session_id: str,
        run_id: str,
        revision: int,
        pending_inputs: list[Any],
    ) -> bool:
        """Release a completed run's unconsumed inputs through the durable ledger."""

        host = cast(_SessionPostprocessHostProtocol, self)
        normalized_session_id = str(session_id or "").strip()
        normalized_run_id = str(run_id or "").strip()
        if not normalized_session_id or not normalized_run_id:
            return False

        captured_turns = list(pending_inputs)
        key = (normalized_session_id, normalized_run_id, int(revision))
        if key in host._pending_input_release_retry_keys:
            return False
        host._pending_input_release_retry_keys.add(key)

        try:
            if await self._release_pending_user_inputs(
                session_id=normalized_session_id,
                pending_inputs=captured_turns,
            ):
                host._pending_input_release_retry_keys.discard(key)
                return True
        except asyncio.CancelledError:
            host._pending_input_release_retry_keys.discard(key)
            raise

        try:
            self._schedule_pending_input_release_retry(
                session_id=normalized_session_id,
                run_id=normalized_run_id,
                revision=revision,
                pending_inputs=captured_turns,
            )
        except Exception:
            host._pending_input_release_retry_keys.discard(key)
            raise
        return False

    def _schedule_pending_input_release_retry(
        self,
        *,
        session_id: str,
        run_id: str,
        revision: int,
        pending_inputs: list[Any],
    ) -> None:
        """Retry one unconsumed input batch without releasing it twice."""

        host = cast(_SessionPostprocessHostProtocol, self)
        key = (session_id, run_id, int(revision))
        captured_turns = list(pending_inputs)

        async def _runner() -> None:
            delay_seconds = _PENDING_INPUT_RELEASE_RETRY_INITIAL_SECONDS
            try:
                while True:
                    await asyncio.sleep(max(0.0, delay_seconds))
                    if await self._release_pending_user_inputs(
                        session_id=session_id,
                        pending_inputs=captured_turns,
                    ):
                        return
                    delay_seconds = min(
                        max(
                            _PENDING_INPUT_RELEASE_RETRY_INITIAL_SECONDS,
                            delay_seconds * 2,
                        ),
                        _PENDING_INPUT_RELEASE_RETRY_MAX_SECONDS,
                    )
            finally:
                host._pending_input_release_retry_keys.discard(key)

        task = asyncio.create_task(
            _runner(),
            name=f"pending-input-release:{session_id}:{run_id}:{revision}",
        )
        host._background_tasks.add(task)
        task.add_done_callback(host._background_tasks.discard)

    async def _notify_memory_session_end(self, session_id: str | None) -> None:
        """Notify L2 that a chat session ended so it can flush staged memory."""
        host = cast(_SessionPostprocessHostProtocol, self)
        if not session_id or host._unified_memory is None:
            return
        on_session_end = getattr(host._unified_memory, "on_session_end", None)
        if on_session_end is None:
            return
        try:
            await on_session_end(session_id)
        except Exception:
            logger.warning(
                "L2 session-end review failed",
                session_id=session_id,
                exc_info=True,
            )

    async def _session_run_status(
        self,
        context: ChatRuntimeContext,
    ) -> str | None:
        host = cast(_SessionPostprocessHostProtocol, self)
        if host._resolve_session_run_status is None:
            return None
        run_id = str(context.session_run_id or "").strip()
        if not run_id:
            return None
        revision = int(context.session_run_revision or 0)
        try:
            status = host._resolve_session_run_status(
                context.session_id,
                run_id,
                revision,
            )
            if inspect.isawaitable(status):
                status = await status
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Failed to resolve chat session run status",
                session_id=context.session_id,
                run_id=run_id,
                revision=revision,
                error=str(exc),
            )
            raise
        normalized = str(status or "").strip()
        return normalized or None

"""Relational persistence composition for the chat domain."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Iterable, Mapping

from magi_plugin_sdk.storage_models.chat_input import (
    ChatCancellation, ChatInputAttempt, ChatInputControl, ChatInputOwner, ChatMergedInput,
)
from magi_plugin_sdk.delivery import DeliveryReceipt
from magi_plugin_sdk.storage_models.chat import (
    ChatAssistantMemoryOutboxRecord,
    ChatAssistantMemoryProjection,
    ChatContextSummaryRecord,
    ChatDeliveryFailureFinalization,
    ChatMessageLabel,
    ChatMessageRecord,
    ChatSessionRecord,
    ChatTurnRecord,
    ChatUserTurnDeliveryRecord,
    CreateUserTurnResult,
)
from magi_plugin_sdk.storage_models.chat_artifacts import CodeAgentDelegationReference
from magi_plugin_sdk.storage_models.chat_model_context import (
    ModelContextBoundary,
    ModelContextCallSnapshot,
    ModelContextItem,
    ModelContextSnapshot,
)
from magi_plugin_sdk.storage_models.delivery_outbox import (
    DeliveryState,
    DeliveryStatus,
    OutboundDelivery,
)
from magi_plugin_sdk.storage_models.delivery_plan import DeliveryPlan
from magi_plugin_sdk.storage_models.delivery_policy import LEASE_MS
from magi_plugin_sdk.storage_models.post_turn import PostTurnBatchLease, PostTurnSource

from magi_chat_storage.assistant_memory_outbox import AssistantMemoryOutbox
from magi_chat_storage.attachments import ChatAttachments
from magi_chat_storage.connections import ChatWriteConnections
from magi_chat_storage.context_summaries import ChatContextSummaries
from magi_chat_storage.delivery_failures import DeliveryFailures
from magi_chat_storage.delivery_outcomes import AssistantOutcomes
from magi_chat_storage.host import ChatStorageHost
from magi_chat_storage.messages import ChatMessages
from magi_chat_storage.model_context import ChatModelContextStore
from magi_chat_storage.outbound_delivery import OutboundDeliveries
from magi_chat_storage.ownership import ChatArtifactOwnershipStore
from magi_chat_storage.post_turn_outbox import PostTurnOutbox
from magi_chat_storage.recall_citations import retire_recall_citations
from magi_chat_storage.relational import ChatDatabase
from magi_chat_storage.run_inputs import RunInputs
from magi_chat_storage.sessions import ChatSessions
from magi_chat_storage.task_execution_budgets import TaskExecutionBudgets
from magi_chat_storage.turns import ChatTurns
from magi_chat_storage.user_turn_acceptance import UserTurnAcceptance
from magi_chat_storage.user_turn_delivery_ledger import UserTurnDeliveryLedger
from magi_chat_storage.user_turn_delivery_recovery import UserTurnDeliveryRecovery


class RelationalChatRepository:
    """Compose chat write transactions for one storage provider."""

    def __init__(self, *, database: ChatDatabase, host: ChatStorageHost) -> None:
        self.database = database
        self.host = host
        self._initialized = False
        self._connections = ChatWriteConnections(database, self.initialize)
        self.assistant_memory_outbox = AssistantMemoryOutbox(database, self.initialize)
        self._attachments = ChatAttachments(host)
        self._sessions = ChatSessions(self._connections)
        self._turns = ChatTurns(self._connections)
        self._messages = ChatMessages(self._connections, self._attachments)
        self._context_summaries = ChatContextSummaries(self._connections)
        self._model_context = ChatModelContextStore(self._connections)
        self._execution_budgets = TaskExecutionBudgets(self._connections)
        self._asset_ownership = ChatArtifactOwnershipStore(database)
        self._acceptance = UserTurnAcceptance(
            self._connections, self._sessions, self._attachments, host,
        )
        self._delivery_ledger = UserTurnDeliveryLedger(self._connections)
        self._delivery_recovery = UserTurnDeliveryRecovery(self._connections, self._model_context)
        self._delivery_failures = DeliveryFailures(self._connections, self._model_context)
        self._inputs = RunInputs(self._connections, self._model_context)
        self._outcomes = AssistantOutcomes(
            self._connections, self._attachments, self._model_context, self.assistant_memory_outbox,
        )
        self._post_turn_outbox = PostTurnOutbox(database)
        self._outbound_deliveries = OutboundDeliveries(database)

    async def initialize(self) -> None:
        if not self._initialized:
            await self.database.initialize()
            self._initialized = True

    async def shutdown(self) -> None:
        """Reset the repository without closing its provider-owned database."""
        self._initialized = False

    def set_assistant_memory_outbox_waker(
        self,
        waker: Callable[[], None] | None,
    ) -> None:
        """Bind the optional process-local wake hint for durable outbox work."""

        self.assistant_memory_outbox.set_waker(waker)

    async def claim_assistant_memory_projections(
        self, *, limit: int = 10, lease_seconds: float = 60.0, now_ms: int | None = None,
    ) -> list[ChatAssistantMemoryOutboxRecord]:
        return await self.assistant_memory_outbox.claim(
            limit=limit, lease_seconds=lease_seconds, now_ms=now_ms,
        )

    async def complete_assistant_memory_projection(
        self, *, canonical_message_id: str, lease_token: str,
    ) -> bool:
        return await self.assistant_memory_outbox.complete(
            canonical_message_id=canonical_message_id, lease_token=lease_token,
        )

    async def retry_assistant_memory_projection(
        self, *, canonical_message_id: str, lease_token: str, retry_delay_ms: int,
        error: str, now_ms: int | None = None,
    ) -> bool:
        return await self.assistant_memory_outbox.retry(
            canonical_message_id=canonical_message_id, lease_token=lease_token, retry_delay_ms=retry_delay_ms,
            error=error, now_ms=now_ms,
        )

    async def cancel_assistant_memory_projection(self, *, canonical_message_id: str) -> bool:
        return await self.assistant_memory_outbox.cancel(canonical_message_id=canonical_message_id)

    async def cancel_assistant_memory_projections(
        self, *, canonical_message_ids: list[str] | tuple[str, ...] = (), session_id: str | None = None,
    ) -> int:
        return await self.assistant_memory_outbox.cancel_many(
            canonical_message_ids=canonical_message_ids, session_id=session_id,
        )

    async def count_assistant_memory_projections(self) -> int:
        return await self.assistant_memory_outbox.count()

    async def get_assistant_memory_projection(
        self, canonical_message_id: str,
    ) -> ChatAssistantMemoryProjection | None:
        return await self.assistant_memory_outbox.get(canonical_message_id)

    async def is_empty(self) -> bool:
        """Return whether the chat store has any durable rows."""
        await self.initialize()
        async with self.database.session() as db:
            for table in ("chat_sessions", "chat_turns", "chat_messages"):
                cur = await db.execute(f"SELECT COUNT(*) FROM {table}")
                row = await cur.fetchone()
                if row is not None and int(row[0] or 0) > 0:
                    return False
        return True

    async def list_active_workspace_paths(self) -> list[str]:
        return await self._sessions.list_active_workspace_paths()

    async def upsert_session(self, record: ChatSessionRecord) -> None:
        return await self._sessions.upsert_session(record)

    async def get_history_version(self, session_id: str) -> int:
        return await self._sessions.get_history_version(session_id)

    async def bump_history_version(self, session_id: str) -> int:
        return await self._sessions.bump_history_version(session_id)

    async def is_session_available(self, *, user_id: str, session_id: str) -> bool:
        return await self._sessions.is_session_available(user_id=user_id, session_id=session_id)

    async def upsert_turn(self, record: ChatTurnRecord) -> None:
        return await self._turns.upsert_turn(record)

    async def get_turn(self, turn_id: str) -> ChatTurnRecord | None:
        return await self._turns.get_turn(turn_id)

    async def get_latest_superseded_turn(self, *, anchor_turn_id: str) -> ChatTurnRecord | None:
        return await self._turns.get_latest_superseded_turn(anchor_turn_id=anchor_turn_id)

    async def append_message(
        self, record: ChatMessageRecord, *, attachment_payloads: list[dict[str, object]] | None = None,
    ) -> None:
        return await self._messages.append_message(record, attachment_payloads=attachment_payloads)

    async def append_session_message_once(
        self, record: ChatMessageRecord, *, workspace_path: str | None,
        parent_message_id: str | None = None,
    ) -> tuple[ChatMessageRecord, bool]:
        return await self._messages.append_session_message_once(
            record, workspace_path=workspace_path, parent_message_id=parent_message_id,
        )

    async def read_session_message(
        self, *, user_id: str, session_id: str, message_id: str, workspace_path: str | None,
    ) -> ChatMessageRecord | None:
        return await self._messages.read_session_message(
            user_id=user_id, session_id=session_id, message_id=message_id, workspace_path=workspace_path,
        )

    async def append_completion_message_once(
        self, record: ChatMessageRecord,
    ) -> tuple[ChatMessageRecord, bool]:
        return await self._messages.append_completion_message_once(record)

    async def mark_message_replaced(self, *, message_id: str, replaced_by_message_id: str) -> None:
        return await self._messages.mark_message_replaced(
            message_id=message_id, replaced_by_message_id=replaced_by_message_id,
        )

    async def get_latest_message_for_turn(
        self, turn_id: str, *, message_kind: str | None = None,
    ) -> ChatMessageRecord | None:
        return await self._messages.get_latest_message_for_turn(turn_id, message_kind=message_kind)

    async def get_latest_message_for_session(
        self, session_id: str, *, role: str | None = None, message_kind: str | None = None,
        exclude_turn_id: str | None = None,
    ) -> ChatMessageRecord | None:
        return await self._messages.get_latest_message_for_session(
            session_id, role=role, message_kind=message_kind, exclude_turn_id=exclude_turn_id,
        )

    async def next_sequence_no(self, *, session_id: str) -> int:
        return await self._messages.next_sequence_no(session_id=session_id)

    async def get_message(self, message_id: str) -> ChatMessageRecord | None:
        return await self._messages.get_message(message_id)

    async def list_messages(
        self, *, session_id: str, start_message_id: str | None = None,
    ) -> list[ChatMessageRecord]:
        return await self._messages.list_messages(
            session_id=session_id, start_message_id=start_message_id,
        )

    async def list_messages_for_turn(self, *, turn_id: str) -> list[ChatMessageRecord]:
        return await self._messages.list_messages_for_turn(turn_id=turn_id)

    async def load_completed_transcripts(
        self, *, user_id: str, session_id: str, turn_ids: tuple[str, ...],
    ) -> dict[str, list[ChatMessageRecord]]:
        return await self._messages.load_completed_transcripts(
            user_id=user_id, session_id=session_id, turn_ids=turn_ids,
        )

    async def forget_recall_citations(self, *, event_ids: list[str]) -> int:
        """Retire matching derived previews in the selected chat database."""
        references = {key for key in event_ids if key}
        if not references:
            return 0
        await self.initialize()
        async with self.database.session() as db:
            await db.begin_write()
            changed = await retire_recall_citations(db, references)
            await db.commit()
            return changed

    async def update_message_label(
        self, *, session_id: str, message_id: str, label: dict[str, object] | ChatMessageLabel | None,
    ) -> ChatMessageRecord | None:
        return await self._messages.update_message_label(
            session_id=session_id, message_id=message_id, label=label,
        )

    async def hide_message(self, *, session_id: str, message_id: str) -> ChatMessageRecord | None:
        return await self._messages.hide_message(session_id=session_id, message_id=message_id)

    async def get_active_context_summary(
        self, *, session_id: str, summary_kind: str, persona_scope: str | None = None,
    ) -> ChatContextSummaryRecord | None:
        return await self._context_summaries.get_active_context_summary(
            session_id=session_id, summary_kind=summary_kind, persona_scope=persona_scope,
        )

    async def activate_context_summary(self, record: ChatContextSummaryRecord) -> None:
        return await self._context_summaries.activate_context_summary(record)

    async def activate_context_summary_if_history_version(
        self, record: ChatContextSummaryRecord, *, expected_history_version: int,
    ) -> bool:
        return await self._context_summaries.activate_context_summary_if_history_version(
            record, expected_history_version=expected_history_version,
        )

    async def load_model_context(
        self, *, session_id: str, run_id: str | None = None, revision: int | None = None,
    ) -> ModelContextSnapshot:
        return await self._model_context.load_model_context(
            session_id=session_id, run_id=run_id, revision=revision,
        )

    async def append_model_context(
        self, *, session_id: str, items: Iterable[ModelContextItem],
        expected_revision: int | None = None, turn_id: str | None = None, run_id: str | None = None,
        step_index: int | None = None,
    ) -> ModelContextSnapshot:
        return await self._model_context.append_model_context(
            session_id=session_id, items=items, expected_revision=expected_revision, turn_id=turn_id,
            run_id=run_id, step_index=step_index,
        )

    async def replace_model_context_surface(
        self, *, session_id: str, items: Iterable[ModelContextItem], expected_revision: int,
        turn_id: str | None = None, run_id: str | None = None, step_index: int | None = None,
    ) -> ModelContextSnapshot:
        return await self._model_context.replace_model_context_surface(
            session_id=session_id, items=items, expected_revision=expected_revision, turn_id=turn_id,
            run_id=run_id, step_index=step_index,
        )

    async def sync_model_context_surface(
        self, *, session_id: str, items: Iterable[ModelContextItem], expected_revision: int,
        turn_id: str | None, run_id: str, step_index: int | None = None,
    ) -> ModelContextSnapshot:
        return await self._model_context.sync_model_context_surface(
            session_id=session_id, items=items, expected_revision=expected_revision, turn_id=turn_id,
            run_id=run_id, step_index=step_index,
        )

    async def prepare_model_context_call(
        self, *, session_id: str, items: Iterable[ModelContextItem], expected_revision: int,
        system_prompt: str, tools: list[dict[str, Any]], boundary_kind: str, turn_id: str | None,
        run_id: str, step_index: int | None = None, request_options: Mapping[str, Any] | None = None,
    ) -> tuple[ModelContextSnapshot, ModelContextBoundary]:
        return await self._model_context.prepare_model_context_call(
            session_id=session_id, items=items, expected_revision=expected_revision,
            system_prompt=system_prompt, tools=tools, boundary_kind=boundary_kind, turn_id=turn_id,
            run_id=run_id, step_index=step_index, request_options=request_options,
        )

    async def record_model_context_boundary(
        self, *, session_id: str, surface_revision: int, system_prompt: str,
        tools: list[dict[str, Any]], boundary_kind: str, turn_id: str | None = None,
        run_id: str | None = None, step_index: int | None = None,
        request_options: Mapping[str, Any] | None = None,
    ) -> ModelContextBoundary:
        return await self._model_context.record_model_context_boundary(
            session_id=session_id, surface_revision=surface_revision, system_prompt=system_prompt,
            tools=tools, boundary_kind=boundary_kind, turn_id=turn_id, run_id=run_id,
            step_index=step_index, request_options=request_options,
        )

    async def load_model_context_call(self, *, boundary_id: str) -> ModelContextCallSnapshot:
        return await self._model_context.load_model_context_call(boundary_id=boundary_id)

    async def reset_model_context(self, *, session_id: str) -> None:
        return await self._model_context.reset_model_context(session_id=session_id)

    async def claim_task_continuation(
        self, *, root_turn_id: str, user_id: str, session_id: str, run_id: str,
    ) -> bool:
        return await self._execution_budgets.claim_task_continuation(
            root_turn_id=root_turn_id, user_id=user_id, session_id=session_id, run_id=run_id,
        )

    async def ensure_task_execution_budget(
        self, *, root_turn_id: str, max_llm_calls: int, max_worker_launches: int,
    ) -> tuple[int, int, int, int]:
        return await self._execution_budgets.ensure_task_execution_budget(
            root_turn_id=root_turn_id, max_llm_calls=max_llm_calls,
            max_worker_launches=max_worker_launches,
        )

    async def reserve_task_execution_budget(
        self, *, root_turn_id: str, resource: str, count: int, max_llm_calls: int,
        max_worker_launches: int,
    ) -> tuple[bool, int, int, int, int]:
        return await self._execution_budgets.reserve_task_execution_budget(
            root_turn_id=root_turn_id, resource=resource, count=count, max_llm_calls=max_llm_calls,
            max_worker_launches=max_worker_launches,
        )

    async def release_task_execution_budget(
        self, *, root_turn_id: str, resource: str, count: int,
    ) -> tuple[int, int, int, int] | None:
        return await self._execution_budgets.release_task_execution_budget(
            root_turn_id=root_turn_id, resource=resource, count=count,
        )

    async def record_consumed(
        self, *, session_id: str, run_id: str, revision: int, message_ids: list[str],
    ) -> None:
        return await self._asset_ownership.record_consumed(
            session_id=session_id, run_id=run_id, revision=revision, message_ids=message_ids,
        )

    async def find_runs_that_consumed(
        self, *, session_id: str, message_id: str,
    ) -> list[tuple[str, int]]:
        return await self._asset_ownership.find_runs_that_consumed(
            session_id=session_id, message_id=message_id,
        )

    async def clear_for_run(self, *, session_id: str, run_id: str) -> None:
        return await self._asset_ownership.clear_for_run(session_id=session_id, run_id=run_id)

    async def register_code_artifact(
        self, reference: CodeAgentDelegationReference, *, created_at_ms: int,
    ) -> None:
        return await self._asset_ownership.register_code_artifact(
            reference, created_at_ms=created_at_ms,
        )

    async def create_user_turn(
        self, *, session_id: str, user_id: str, turn_id: str, message_text: str,
        attachment_payloads: list[dict[str, object]] | None = None,
        message_payload: dict[str, object] | None = None, created_at_ms: int,
        reply_to_message_id: str | None = None, run_id: str | None = None, run_revision: int = 0,
        run_disposition: str | None = None, persona_id: str | None = None,
        runtime_envelope: dict[str, object] | None = None, request_fingerprint: str = '',
    ) -> ChatMessageRecord:
        result = await self.create_user_turn_once(
            session_id=session_id,
            user_id=user_id,
            turn_id=turn_id,
            message_text=message_text,
            attachment_payloads=attachment_payloads,
            message_payload=message_payload,
            created_at_ms=created_at_ms,
            reply_to_message_id=reply_to_message_id,
            run_id=run_id,
            run_revision=run_revision,
            run_disposition=run_disposition,
            persona_id=persona_id,
            runtime_envelope=runtime_envelope,
            request_fingerprint=request_fingerprint,
        )
        return result.message

    async def create_user_turn_once(
        self, *, session_id: str, user_id: str, turn_id: str, message_text: str,
        attachment_payloads: list[dict[str, object]] | None = None,
        message_payload: dict[str, object] | None = None, created_at_ms: int,
        reply_to_message_id: str | None = None, run_id: str | None = None, run_revision: int = 0,
        run_disposition: str | None = None, persona_id: str | None = None,
        runtime_envelope: dict[str, object] | None = None, request_fingerprint: str = '',
    ) -> CreateUserTurnResult:
        return await self._acceptance.create_user_turn_once(
            session_id=session_id, user_id=user_id, turn_id=turn_id, message_text=message_text,
            attachment_payloads=attachment_payloads, message_payload=message_payload,
            created_at_ms=created_at_ms, reply_to_message_id=reply_to_message_id, run_id=run_id,
            run_revision=run_revision, run_disposition=run_disposition, persona_id=persona_id,
            runtime_envelope=runtime_envelope, request_fingerprint=request_fingerprint,
        )

    async def load_user_turn_once(
        self, *, turn_id: str, request_fingerprint: str,
    ) -> CreateUserTurnResult | None:
        return await self._acceptance.load_user_turn_once(
            turn_id=turn_id, request_fingerprint=request_fingerprint,
        )

    async def mark_user_turn_projection_completed(self, *, turn_id: str, updated_at_ms: int) -> None:
        return await self._delivery_ledger.mark_user_turn_projection_completed(
            turn_id=turn_id, updated_at_ms=updated_at_ms,
        )

    async def get_user_turn_delivery(self, *, turn_id: str) -> ChatUserTurnDeliveryRecord | None:
        return await self._delivery_ledger.get_user_turn_delivery(turn_id=turn_id)

    async def prepare_user_turn_delivery_attempt(
        self, *, turn_id: str, expected_attempt_no: int, updated_at_ms: int,
    ) -> ChatUserTurnDeliveryRecord | None:
        return await self._delivery_ledger.prepare_user_turn_delivery_attempt(
            turn_id=turn_id, expected_attempt_no=expected_attempt_no, updated_at_ms=updated_at_ms,
        )

    async def mark_user_turn_delivery_queued(
        self, *, turn_id: str, delivery_attempt_no: int, command_id: int, updated_at_ms: int,
    ) -> bool:
        return await self._delivery_ledger.mark_user_turn_delivery_queued(
            turn_id=turn_id, delivery_attempt_no=delivery_attempt_no, command_id=command_id,
            updated_at_ms=updated_at_ms,
        )

    async def mark_user_turn_delivery_admitted(
        self, *, turn_id: str, delivery_attempt_no: int, command_id: int, updated_at_ms: int,
    ) -> bool:
        return await self._delivery_ledger.mark_user_turn_delivery_admitted(
            turn_id=turn_id, delivery_attempt_no=delivery_attempt_no, command_id=command_id,
            updated_at_ms=updated_at_ms,
        )

    async def mark_user_turn_delivery_terminal(
        self, *, turn_id: str, delivery_attempt_no: int, command_id: int, updated_at_ms: int,
    ) -> bool:
        return await self._delivery_ledger.mark_user_turn_delivery_terminal(
            turn_id=turn_id, delivery_attempt_no=delivery_attempt_no, command_id=command_id,
            updated_at_ms=updated_at_ms,
        )

    async def reconcile_user_turn_terminal_surface(
        self, *, turn_id: str, expected_attempt_no: int, updated_at_ms: int,
    ) -> bool:
        return await self._delivery_recovery.reconcile_user_turn_terminal_surface(
            turn_id=turn_id, expected_attempt_no=expected_attempt_no, updated_at_ms=updated_at_ms,
        )

    async def quarantine_invalid_user_turn_delivery(
        self, *, turn_id: str, expected_attempt_no: int, user_message: str, updated_at_ms: int,
    ) -> bool:
        return await self._delivery_recovery.quarantine_invalid_user_turn_delivery(
            turn_id=turn_id, expected_attempt_no=expected_attempt_no, user_message=user_message,
            updated_at_ms=updated_at_ms,
        )

    async def finalize_user_turn_delivery_failure(
        self, *, owner: ChatInputOwner, user_message: str,
        failure_stage: str, error_type: str, updated_at_ms: int,
    ) -> ChatDeliveryFailureFinalization:
        return await self._delivery_failures.finalize_user_turn_delivery_failure(
            owner=owner, user_message=user_message, failure_stage=failure_stage, error_type=error_type,
            updated_at_ms=updated_at_ms,
        )

    async def commit_user_turn_assistant_outcome(
        self, *, post_turn_source: PostTurnSource, owner: ChatInputOwner,
        messages: list[ChatMessageRecord],
        attachment_payloads_by_message_id: dict[str, list[dict[str, object]] | None],
        trace_id: str | None, execution_mode: str | None, ux_plan: dict[str, Any] | None,
        response_mode: str, started_at_ms: int, completed_at_ms: int,
        context_usage: dict[str, Any] | None = None, run_id: str | None = None, run_revision: int = 0,
        run_disposition: str | None = None, terminal_status: str = 'completed',
        terminal_error: str | None = None, delivery_plan: DeliveryPlan | None = None,
    ) -> list[ChatMessageRecord] | None:
        return await self._outcomes.commit_user_turn_assistant_outcome(
            post_turn_source=post_turn_source, owner=owner,
            messages=messages, attachment_payloads_by_message_id=attachment_payloads_by_message_id,
            trace_id=trace_id, execution_mode=execution_mode, ux_plan=ux_plan,
            response_mode=response_mode, started_at_ms=started_at_ms, completed_at_ms=completed_at_ms,
            context_usage=context_usage, run_id=run_id, run_revision=run_revision,
            run_disposition=run_disposition, terminal_status=terminal_status,
            terminal_error=terminal_error, delivery_plan=delivery_plan,
        )

    async def commit_unmanaged_assistant_outcome(
        self, *, post_turn_source: PostTurnSource, turn_id: str,
        messages: list[ChatMessageRecord],
        attachment_payloads_by_message_id: dict[str, list[dict[str, object]] | None],
        trace_id: str | None, execution_mode: str | None, ux_plan: dict[str, Any] | None,
        response_mode: str, started_at_ms: int, completed_at_ms: int,
        context_usage: dict[str, Any] | None = None, run_id: str | None = None, run_revision: int = 0,
        run_disposition: str | None = None, terminal_status: str = 'completed',
        terminal_error: str | None = None, delivery_plan: DeliveryPlan | None = None,
    ) -> list[ChatMessageRecord] | None:
        return await self._outcomes.commit_unmanaged_assistant_outcome(
            post_turn_source=post_turn_source, turn_id=turn_id, messages=messages,
            attachment_payloads_by_message_id=attachment_payloads_by_message_id, trace_id=trace_id,
            execution_mode=execution_mode, ux_plan=ux_plan, response_mode=response_mode,
            started_at_ms=started_at_ms, completed_at_ms=completed_at_ms, context_usage=context_usage,
            run_id=run_id, run_revision=run_revision, run_disposition=run_disposition,
            terminal_status=terminal_status, terminal_error=terminal_error, delivery_plan=delivery_plan,
        )

    async def claim_admitted_run(
        self, *, owner: ChatInputOwner, run_id: str, run_revision: int, updated_at_ms: int,
    ) -> bool:
        return await self._inputs.claim_admitted_run(
            owner=owner, run_id=run_id, run_revision=run_revision, updated_at_ms=updated_at_ms,
        )

    async def merge_admitted_run_inputs(
        self, *, session_id: str, user_id: str, root: ChatInputAttempt, run_id: str,
        run_revision: int, inputs: tuple[ChatInputAttempt, ...], updated_at_ms: int,
    ) -> tuple[ChatMergedInput, ...] | None:
        return await self._inputs.merge_admitted_run_inputs(
            session_id=session_id, user_id=user_id, root=root, run_id=run_id, run_revision=run_revision,
            inputs=inputs, updated_at_ms=updated_at_ms,
        )

    async def cancel_user_turn_delivery_if_active(
        self, *, turn_id: str, expected_session_id: str, expected_user_id: str | None,
        run_id: str | None, run_revision: int, reason: str, updated_at_ms: int,
        expected_attempt: ChatInputAttempt | None, control: ChatInputControl | None = None,
    ) -> ChatCancellation | None:
        return await self._inputs.cancel_user_turn_delivery_if_active(
            turn_id=turn_id, expected_session_id=expected_session_id, expected_user_id=expected_user_id,
            run_id=run_id, run_revision=run_revision, reason=reason, updated_at_ms=updated_at_ms,
            expected_attempt=expected_attempt, control=control,
        )

    async def list_ready_post_turn_outcomes(self) -> list[dict[str, Any]]:
        return await self._post_turn_outbox.list_ready_post_turn_outcomes()

    async def claim_post_turn_batch(
        self, outcome_ids: tuple[str, ...], *, lease_seconds: float = 300,
    ) -> PostTurnBatchLease | None:
        return await self._post_turn_outbox.claim_post_turn_batch(
            outcome_ids, lease_seconds=lease_seconds,
        )

    async def ensure_post_turn_lease(self, lease: PostTurnBatchLease) -> None:
        return await self._post_turn_outbox.ensure_post_turn_lease(lease)

    async def save_post_turn_analysis(
        self, lease: PostTurnBatchLease, analysis: dict[str, Any],
    ) -> None:
        return await self._post_turn_outbox.save_post_turn_analysis(lease, analysis)

    async def settle_post_turn_effect(self, lease: PostTurnBatchLease, effect: str) -> None:
        return await self._post_turn_outbox.settle_post_turn_effect(lease, effect)

    async def replace_post_turn_attention(
        self, lease: PostTurnBatchLease, analysis: dict[str, Any],
    ) -> None:
        return await self._post_turn_outbox.replace_post_turn_attention(lease, analysis)

    async def finish_post_turn_batch(
        self, lease: PostTurnBatchLease, *, error: str | None = None, defer_until_ms: int | None = None,
    ) -> bool:
        return await self._post_turn_outbox.finish_post_turn_batch(
            lease, error=error, defer_until_ms=defer_until_ms,
        )

    async def cancel_post_turn_outcomes(
        self, *, session_id: str, turn_ids: tuple[str, ...] = (), cutoff_at: float | None = None,
    ) -> int:
        return await self._post_turn_outbox.cancel_post_turn_outcomes(
            session_id=session_id, turn_ids=turn_ids, cutoff_at=cutoff_at,
        )

    async def post_turn_status(self) -> dict[str, Any]:
        return await self._post_turn_outbox.post_turn_status()

    async def retry_failed_post_turn_batches(self, *, limit: int = 100) -> int:
        return await self._post_turn_outbox.retry_failed_post_turn_batches(limit=limit)

    async def claim_outbound_delivery(
        self, *, now_ms: int, message_id: str | None = None, lease_ms: int = LEASE_MS,
    ) -> OutboundDelivery | None:
        return await self._outbound_deliveries.claim_outbound_delivery(
            now_ms=now_ms, message_id=message_id, lease_ms=lease_ms,
        )

    async def begin_outbound_attempt(
        self, item: OutboundDelivery, *, retry_safe: bool, now_ms: int,
    ) -> bool:
        return await self._outbound_deliveries.begin_outbound_attempt(
            item, retry_safe=retry_safe, now_ms=now_ms,
        )

    async def settle_outbound_delivery(
        self, item: OutboundDelivery, *, state: DeliveryState, now_ms: int,
        receipt: DeliveryReceipt | None = None, error: str | None = None, retry_at_ms: int = 0,
    ) -> bool:
        return await self._outbound_deliveries.settle_outbound_delivery(
            item, state=state, now_ms=now_ms, receipt=receipt, error=error, retry_at_ms=retry_at_ms,
        )

    async def list_outbound_deliveries(self, *, message_id: str) -> list[OutboundDelivery]:
        return await self._outbound_deliveries.list_outbound_deliveries(message_id=message_id)

    async def cancel_run_outbound_deliveries(
        self, *, session_id: str, run_id: str, now_ms: int,
    ) -> None:
        return await self._outbound_deliveries.cancel_run_outbound_deliveries(
            session_id=session_id, run_id=run_id, now_ms=now_ms,
        )

    async def list_run_outbound_deliveries(
        self, *, session_id: str, run_id: str,
    ) -> list[OutboundDelivery]:
        return await self._outbound_deliveries.list_run_outbound_deliveries(
            session_id=session_id, run_id=run_id,
        )

    async def list_recent_outbound_status(self, *, limit: int = 50) -> list[DeliveryStatus]:
        return await self._outbound_deliveries.list_recent_outbound_status(limit=limit)

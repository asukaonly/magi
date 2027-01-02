from __future__ import annotations

from _shared.memory_stores import build_l1_store, build_memory_store

import asyncio
import sqlite3
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from magi.chat import ingress_delivery, ingress_interactions, ingress_receipts
from magi.chat.user_turn_delivery import projection as turn_projection
from magi.events import user_message_dispatch as dispatch_errors
from magi.events.runtime_queue import UserMessageScheduleOutcome, UserMessageScheduleResult
from magi.chat import ingress as service
from magi.chat.contracts import ChatMessageRecord, ChatUserTurnDeliveryRecord, CreateUserTurnResult
from magi_plugin_sdk.storage_models.chat_attachments import build_user_message_payload_json
from magi.chat import first_context_projection as projection_confirmation
from magi.core.operation_barrier import AsyncOperationBarrier
from magi.core.client_environment import ClientEnvironment
from magi.i18n import language_context
from magi.utils.runtime import get_runtime_paths, set_runtime_dir
from magi_plugin_sdk.endpoints import EndpointRef


class _FakeBus:
    def __init__(self, publish_result: bool = True) -> None:
        self.publish_result = publish_result
        self.events: list[object] = []

    async def publish(self, event) -> bool:
        self.events.append(event)
        return self.publish_result

    async def get_stats(self) -> dict[str, int]:
        return {"queue_size": 5}


class _FakeRuntimeCommandQueue:
    def __init__(self, queue_size: int = 5) -> None:
        self.queue_size = queue_size
        self.commands: list[object] = []
        self.next_command_id = 1

    @asynccontextmanager
    async def user_message_operation(self):  # type: ignore[no-untyped-def]
        yield

    async def is_user_message_scope_blocked(self, **scope) -> bool:  # type: ignore[no-untyped-def]
        _ = scope
        return False

    async def schedule_user_message(self, command) -> UserMessageScheduleResult:
        for index, existing in enumerate(self.commands, start=1):
            if (
                existing.correlation_id == command.correlation_id
                and existing.delivery_attempt_no == command.delivery_attempt_no
            ):
                return UserMessageScheduleResult(UserMessageScheduleOutcome.EXISTING, index, command.delivery_attempt_no)
        self.commands.append(command)
        command_id = self.next_command_id
        self.next_command_id += 1
        return UserMessageScheduleResult(UserMessageScheduleOutcome.SCHEDULED, command_id, command.delivery_attempt_no)

    async def get_stats(self) -> dict[str, int]:
        return {"pending_count": self.queue_size}


class _FakeChatStore:
    def __init__(self) -> None:
        self.created_turns: list[dict[str, object]] = []
        self.turns_by_id: dict[str, ChatMessageRecord] = {}
        self.delivery_by_id: dict[str, dict[str, object]] = {}
        self.runtime_envelope_by_id: dict[str, dict[str, object]] = {}
        self.request_fingerprint_by_id: dict[str, str] = {}

    async def load_user_turn_once(
        self,
        *,
        turn_id: str,
        request_fingerprint: str,
    ):  # type: ignore[no-untyped-def]
        existing = self.turns_by_id.get(turn_id)
        if existing is None:
            return None
        if self.request_fingerprint_by_id[turn_id] != request_fingerprint:
            raise ingress_receipts.ChatTurnConflictError("turn request conflict")
        delivery = self.delivery_by_id[turn_id]
        return CreateUserTurnResult(
            message=existing, created=False, runtime_envelope=dict(self.runtime_envelope_by_id[turn_id]),
            **delivery,
        )

    async def create_user_turn_once(
        self,
        *,
        session_id: str,
        user_id: str,
        turn_id: str,
        message_text: str,
        attachment_payloads: list[dict[str, object]] | None = None,
        message_payload: dict[str, object] | None = None,
        created_at_ms: int,
        reply_to_message_id: str | None = None,
        persona_id: str | None = None,
        runtime_envelope: dict[str, object],
        request_fingerprint: str,
    ):  # type: ignore[no-untyped-def]
        existing = self.turns_by_id.get(turn_id)
        if existing is not None:
            return await self.load_user_turn_once(turn_id=turn_id, request_fingerprint=request_fingerprint)
        self.created_turns.append(
            {
                "session_id": session_id,
                "user_id": user_id,
                "turn_id": turn_id,
                "message_text": message_text,
                "attachment_payloads": list(attachment_payloads or []),
                "message_payload": dict(message_payload or {}),
                "created_at_ms": created_at_ms,
                "reply_to_message_id": reply_to_message_id,
                "persona_id": persona_id,
            }
        )
        created = ChatMessageRecord(
            message_id=f"msg-{turn_id}", session_id=session_id, turn_id=turn_id, user_id=user_id,
            role="user", message_kind="user_text", content_text=message_text,
            payload_json=build_user_message_payload_json(attachment_payloads, message_payload),
            is_final=True, is_visible=True, created_at_ms=created_at_ms,
            sequence_no=1, replaces_message_id=None, replaced_by_message_id=None,
            persona_id=persona_id, reply_to_message_id=reply_to_message_id,
        )
        self.turns_by_id[turn_id] = created
        self.delivery_by_id[turn_id] = {
            "projection_completed": False,
            "delivery_attempt_no": 0,
            "delivery_state": "ready",
            "current_command_id": None,
        }
        self.runtime_envelope_by_id[turn_id] = dict(runtime_envelope)
        self.request_fingerprint_by_id[turn_id] = request_fingerprint
        return CreateUserTurnResult(
            message=created, created=True, runtime_envelope=dict(runtime_envelope),
            **self.delivery_by_id[turn_id],
        )

    async def mark_user_turn_projection_completed(
        self, *, turn_id: str, updated_at_ms: int
    ) -> None:
        _ = updated_at_ms
        self.delivery_by_id[turn_id]["projection_completed"] = True

    async def mark_user_turn_delivery_queued(
        self,
        *,
        turn_id: str,
        delivery_attempt_no: int,
        command_id: int,
        updated_at_ms: int,
    ) -> bool:
        _ = updated_at_ms
        delivery = self.delivery_by_id[turn_id]
        if (
            delivery["delivery_state"] != "ready"
            or delivery["delivery_attempt_no"] != delivery_attempt_no
            or delivery["current_command_id"] is not None
        ):
            return False
        delivery["delivery_state"] = "queued"
        delivery["current_command_id"] = command_id
        return True

    async def get_user_turn_delivery(self, *, turn_id: str) -> ChatUserTurnDeliveryRecord | None:
        delivery = self.delivery_by_id.get(turn_id)
        if delivery is None:
            return None
        message = self.turns_by_id[turn_id]
        return ChatUserTurnDeliveryRecord(
            user_id=message.user_id, session_id=message.session_id, turn_id=turn_id,
            message_id=message.message_id, message_text=message.content_text,
            message_payload_json=message.payload_json, reply_to_message_id=message.reply_to_message_id,
            runtime_envelope=self.runtime_envelope_by_id[turn_id],
            request_fingerprint=self.request_fingerprint_by_id[turn_id],
            created_at_ms=message.created_at_ms, sequence_no=message.sequence_no, **delivery,
        )


class _FakeChatProjector:
    def __init__(self) -> None:
        self.user_messages: list[dict[str, object]] = []

    async def project_user_message(self, **kwargs):  # type: ignore[no-untyped-def]
        self.user_messages.append(dict(kwargs))


class _FakeChatMessageNotifier:
    def __init__(self) -> None:
        self.upserts: list[dict[str, str]] = []

    async def broadcast_chat_message_upsert(
        self,
        *,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> None:
        self.upserts.append(
            {
                "user_id": user_id,
                "session_id": session_id,
                "message_id": message_id,
            }
        )


@pytest.fixture(autouse=True)
def _default_chat_projector(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    projector = _FakeChatProjector()
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: projector)
    return projector


class _FakeChatReadService:
    def __init__(self, workspace_path: str | None) -> None:
        self.workspace_path = workspace_path

    async def aget_session_summary(self, user_id: str, session_id: str):  # type: ignore[no-untyped-def]
        return type(
            "_Summary",
            (),
            {"workspace_path": self.workspace_path, "user_id": user_id, "session_id": session_id},
        )()


@pytest.mark.asyncio
async def test_client_environment_is_turn_bound_and_excluded_from_memory_and_retry_identity(monkeypatch):
    queue = _FakeRuntimeCommandQueue()
    store = _FakeChatStore()
    projector = _FakeChatProjector()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: projector)
    kwargs = dict(source="api", user_id="u1", session_id="session-environment",
                  client_turn_id="turn-environment", message="What time is it?")
    first = await service.dispatch_user_message(
        **kwargs, client_environment=ClientEnvironment(timezone="Asia/Shanghai", os="windows"),
    )
    retry = await service.dispatch_user_message(
        **kwargs, client_environment=ClientEnvironment(timezone="America/New_York", os="macos"),
    )
    assert first.success and retry.success
    assert len(store.created_turns) == 1
    assert store.runtime_envelope_by_id["turn-environment"]["client_environment"] == {
        "timezone": "Asia/Shanghai", "os": "windows",
    }
    assert "client_environment" not in store.created_turns[0]["message_payload"]
    assert "client_environment" not in queue.commands[0].metadata
    assert "Asia/Shanghai" not in str(projector.user_messages)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "projection", "enqueue", "cancel"])
async def test_turn_reserves_before_projection_only_until_runtime_handoff(monkeypatch, failure):
    queue = _FakeRuntimeCommandQueue()
    store = _FakeChatStore()
    reserve = Mock()
    ticket = reserve.return_value
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(service, "reserve_foreground", reserve)

    async def project(submission, persisted):
        reserve.assert_called_once_with(service.LLMScenario.CORE, ttl_seconds=2.0)
        assert store.created_turns and not queue.commands
        ticket.release.assert_not_called()
        if failure == "cancel":
            raise asyncio.CancelledError()
        if failure == "projection":
            return False, ingress_delivery._chat_projection_failed_outcome(submission, persisted)
        return True, None

    monkeypatch.setattr(service, "_project_user_message", project)
    if failure == "enqueue":
        monkeypatch.setattr(queue, "schedule_user_message", AsyncMock(side_effect=RuntimeError("offline")))
    kwargs = dict(source="api", user_id="u1", session_id="session", client_turn_id="turn", message="hello")
    if failure == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await service.dispatch_user_message(**kwargs)
    else:
        result = await service.dispatch_user_message(**kwargs)
        assert result.success is (failure is None)
    if failure:
        ticket.release.assert_called_once_with()
        assert not queue.commands
    else:
        assert (await service.dispatch_user_message(**kwargs)).success
        assert len(queue.commands) == len(store.created_turns) == reserve.call_count == 1
        ticket.release.assert_not_called()


@dataclass(slots=True)
class _FakeAskState:
    request_id: str
    status: str = "pending"
    expires_at: float | None = None
    options: tuple[str, ...] = ()
    allow_free_text: bool = True


class _FakeControlSessionStore:
    def __init__(self, ask_state: _FakeAskState | None) -> None:
        self._ask_state = ask_state

    def ask_state(self, session_id: str) -> _FakeAskState | None:
        return self._ask_state if session_id == "session-for-u1" else None


class _FakeControlInteractionBroker:
    def __init__(self, resolve_result: bool = True) -> None:
        self.resolve_result = resolve_result
        self.resolutions: list[dict[str, object]] = []

    async def resolve(self, *, interaction_id: str, kind: str, response: object) -> bool:
        self.resolutions.append(
            {
                "interaction_id": interaction_id,
                "kind": kind,
                "response": response,
            }
        )
        return self.resolve_result


@pytest.mark.asyncio
async def test_dispatch_user_message_returns_message_bus_error_when_bus_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        service,
        "require_runtime_command_queue",
        lambda: (_ for _ in ()).throw(RuntimeError("missing")),
    )

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="hello",
    )

    assert outcome.success is False
    assert outcome.error_code == dispatch_errors.RUNTIME_COMMAND_QUEUE_NOT_INITIALIZED


@pytest.mark.asyncio
async def test_ingress_commits_persona_turn_and_projection_before_runtime_enqueue(
    monkeypatch, runtime_paths_with_schema
):
    from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore

    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    projector = _FakeChatProjector()
    queue = _FakeRuntimeCommandQueue()
    enqueue = queue.schedule_user_message
    observed = []

    async def verify_committed_then_enqueue(command):
        with sqlite3.connect(store.db_path) as db:
            rows = db.execute(
                "SELECT message_id, content_text, persona_id FROM chat_messages WHERE turn_id = ? AND role = 'user'",
                (command.turn_id,),
            ).fetchall()
        assert len(rows) == 1
        message_id, content, persona_id = rows[0]
        assert content == command.message == "hello"
        assert persona_id == "persona-active"
        assert len(projector.user_messages) == 1
        assert projector.user_messages[0]["message_id"] == message_id
        assert projector.user_messages[0]["metadata"] == {}
        observed.append(message_id)
        return await enqueue(command)

    monkeypatch.setattr(queue, "schedule_user_message", verify_committed_then_enqueue)
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: projector)
    monkeypatch.setattr(
        ingress_receipts, "_resolve_active_persona_id", AsyncMock(return_value="persona-active")
    )
    try:
        outcome = await service.dispatch_user_message(
            source="api",
            user_id="u1",
            message="hello",
            session_id="session-for-u1",
            metadata={"origin": "test"},
        )
        assert outcome.success is True
        assert outcome.session_id == "session-for-u1"
        assert observed == [outcome.message_id]
        assert outcome.queue_size == 5
        assert len(queue.commands) == 1
        command = queue.commands[0]
        assert (
            command.source,
            command.user_id,
            command.session_id,
            command.turn_id,
            command.message,
            command.runtime_namespace,
            {key: value for key, value in command.metadata.items() if key != "ingress"},
        ) == (
            "api",
            "u1",
            outcome.session_id,
            outcome.turn_id,
            "hello",
            "desktop",
            {"origin": "test"},
        )
        assert command.metadata["ingress"]["event_id"] == outcome.turn_id
        assert command.metadata["ingress"]["origin"]["target_id"] == outcome.session_id
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_dispatch_user_message_persists_explicit_reasoning_preference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="Plan a day trip",
        session_id="session-for-u1",
        metadata={"reasoning_preference": "fast"},
    )

    assert outcome.success is True
    assert chat_store.created_turns[0]["message_text"] == "Plan a day trip"
    assert chat_store.created_turns[0]["message_payload"] == {
        "reasoning_preference": "fast",
    }
    assert queue.commands[0].metadata["reasoning_preference"] == "fast"


@pytest.mark.asyncio
async def test_fixed_reasoning_retry_retains_the_envelope_and_projects_only_the_label(monkeypatch):
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    fixed = {"effort": "minimal", "model_key": "a" * 64}
    args = dict(
        source="api", user_id="u1", message="Plan a day trip", session_id="session-for-u1",
        client_turn_id="turn-fixed", metadata={"fixed_reasoning": fixed},
    )
    assert (await service.dispatch_user_message(**args)).success
    assert chat_store.created_turns[0]["message_text"] == "Plan a day trip"
    assert chat_store.created_turns[0]["message_payload"] == {"reasoning_effort": "minimal"}
    assert queue.commands[0].metadata["fixed_reasoning"] == fixed
    assert (await service.dispatch_user_message(
        **args, validate_new_turn=lambda _: pytest.fail("An accepted retry must reuse its original envelope"),
    )).success
    assert len(chat_store.created_turns) == 1
    args["metadata"] = {"fixed_reasoning": {**fixed, "effort": "high"}}
    assert not (await service.dispatch_user_message(**args)).success


@pytest.mark.asyncio
async def test_dispatch_accepts_agent_admission_before_queue_stage_is_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat_store = _FakeChatStore()

    class _FastAdmissionQueue(_FakeRuntimeCommandQueue):
        async def schedule_user_message(self, command) -> UserMessageScheduleResult:
            result = await super().schedule_user_message(command)
            delivery = chat_store.delivery_by_id[command.turn_id]
            delivery["delivery_state"] = "admitted"
            delivery["current_command_id"] = result.command_id
            return result

    queue = _FastAdmissionQueue()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="fast handoff",
        session_id="session-fast-admission",
        client_turn_id="turn-fast-admission",
    )

    assert outcome.success is True
    assert chat_store.delivery_by_id["turn-fast-admission"] == {
        "projection_completed": False,
        "delivery_attempt_no": 0,
        "delivery_state": "admitted",
        "current_command_id": 1,
    }


@pytest.mark.asyncio
async def test_dispatch_rejects_deleted_scope_before_chat_or_memory_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BlockedQueue(_FakeRuntimeCommandQueue):
        async def is_user_message_scope_blocked(self, **scope) -> bool:  # type: ignore[no-untyped-def]
            return scope["session_id"] == "session-deleted"

    queue = _BlockedQueue()
    chat_store = _FakeChatStore()
    chat_projector = _FakeChatProjector()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: chat_projector)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="must not be recreated",
        session_id="session-deleted",
        client_turn_id="turn-deleted",
    )

    assert outcome.success is False
    assert outcome.error_code == dispatch_errors.CHAT_SCOPE_DELETED
    assert chat_store.created_turns == []
    assert chat_projector.user_messages == []
    assert queue.commands == []


@pytest.mark.asyncio
async def test_dispatch_user_message_persists_and_enqueues_recall_feedback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    chat_projector = _FakeChatProjector()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: chat_projector)

    feedback = {
        "kind": "item_irrelevant",
        "target_message_id": "assistant-1",
        "finding_ref": "event:event-1",
    }
    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="Leave this record out.",
        session_id="session-for-u1",
        reply_to_message_id="assistant-1",
        metadata={"recall_feedback": feedback},
    )

    assert outcome.success is True
    assert chat_store.created_turns[0]["message_payload"] == {
        "recall_feedback": feedback,
    }
    assert queue.commands[0].metadata["recall_feedback"] == feedback
    assert chat_projector.user_messages[0]["interaction_kind"] == "recall_feedback"


@pytest.mark.asyncio
async def test_dispatch_user_message_resolves_pending_ask_before_chat_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    broker = _FakeControlInteractionBroker()
    ask_state = _FakeAskState(request_id="ask-1")
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(
        ingress_interactions, "resolve_control_session_store", lambda: _FakeControlSessionStore(ask_state)
    )
    monkeypatch.setattr(ingress_interactions, "resolve_control_interaction_broker", lambda: broker)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="  main  ",
        session_id="session-for-u1",
    )

    assert outcome.success is True
    assert outcome.handled_as == "ask_response"
    assert outcome.ask_request_id == "ask-1"
    assert outcome.session_id == "session-for-u1"
    assert chat_store.created_turns == []
    assert queue.commands == []
    assert broker.resolutions == [
        {
            "interaction_id": "ask-1",
            "kind": "ask",
            "response": "main",
        }
    ]


@pytest.mark.asyncio
async def test_dispatch_user_message_rejects_non_option_choice_only_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    broker = _FakeControlInteractionBroker()
    ask_state = _FakeAskState(
        request_id="ask-1",
        options=("main", "later"),
        allow_free_text=False,
    )
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(
        ingress_interactions,
        "resolve_control_session_store",
        lambda: _FakeControlSessionStore(ask_state),
    )
    monkeypatch.setattr(ingress_interactions, "resolve_control_interaction_broker", lambda: broker)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="something else",
        session_id="session-for-u1",
    )

    assert outcome.success is False
    assert outcome.error_code == dispatch_errors.ASK_RESPONSE_OPTION_REQUIRED
    assert outcome.handled_as == "ask_response"
    assert broker.resolutions == []
    assert chat_store.created_turns == []
    assert queue.commands == []


@pytest.mark.asyncio
async def test_dispatch_recall_feedback_does_not_answer_a_pending_ask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    broker = _FakeControlInteractionBroker()
    ask_state = _FakeAskState(request_id="ask-1")
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(
        ingress_interactions,
        "resolve_control_session_store",
        lambda: _FakeControlSessionStore(ask_state),
    )
    monkeypatch.setattr(ingress_interactions, "resolve_control_interaction_broker", lambda: broker)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="Leave that record out.",
        session_id="session-for-u1",
        metadata={
            "recall_feedback": {
                "kind": "item_irrelevant",
                "target_message_id": "assistant-1",
                "finding_ref": "event:event-1",
            }
        },
    )

    assert outcome.success is False
    assert outcome.error_code == dispatch_errors.RECALL_FEEDBACK_PENDING_ASK
    assert broker.resolutions == []
    assert chat_store.created_turns == []
    assert queue.commands == []


@pytest.mark.asyncio
async def test_dispatch_user_message_rejects_pending_ask_answer_with_attachments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    broker = _FakeControlInteractionBroker()
    ask_state = _FakeAskState(request_id="ask-1")
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(
        ingress_interactions, "resolve_control_session_store", lambda: _FakeControlSessionStore(ask_state)
    )
    monkeypatch.setattr(ingress_interactions, "resolve_control_interaction_broker", lambda: broker)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="main",
        session_id="session-for-u1",
        attachments=[{"kind": "file", "attachment_id": "att-1"}],
    )

    assert outcome.success is False
    assert outcome.error_code == dispatch_errors.ASK_RESPONSE_ATTACHMENTS_UNSUPPORTED
    assert outcome.handled_as == "ask_response"
    assert chat_store.created_turns == []
    assert queue.commands == []
    assert broker.resolutions == []


@pytest.mark.asyncio
async def test_dispatch_user_message_does_not_project_caller_queue_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    chat_projector = _FakeChatProjector()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: chat_projector)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="hello",
        session_id="session-for-u1",
        metadata={
            "origin": "test",
            "l2_batch_owner": "bootstrap:u1:test",
            "l2_batch_max_events": 1,
        },
    )

    assert outcome.success is True
    assert chat_projector.user_messages[0]["metadata"] == {}


@pytest.mark.asyncio
async def test_dispatch_user_message_carries_attachments_and_workspace_path_into_runtime_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="",
        session_id="session-for-u1",
        attachments=[{"kind": "image", "attachment_id": "att-1"}],
        workspace_path="/tmp/magi",
    )

    assert outcome.success is True
    command = queue.commands[0]
    assert len(command.attachments) == 1
    assert command.attachments[0]["kind"] == "image"
    assert command.attachments[0]["attachment_id"] == "att-1"
    assert command.attachments[0]["session_id"] == "session-for-u1"
    assert command.attachments[0]["turn_id"] == outcome.turn_id
    assert command.workspace_path == "/tmp/magi"


@pytest.mark.asyncio
async def test_dispatch_user_message_prepares_text_attachment_before_enqueue(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    original_runtime_base = get_runtime_paths().base_dir
    set_runtime_dir(tmp_path / "runtime")
    try:
        queue = _FakeRuntimeCommandQueue()
        chat_store = _FakeChatStore()
        monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
        monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
        attachment_dir = get_runtime_paths().chat_files_dir / "session-for-u1" / "turn-client-1"
        attachment_dir.mkdir(parents=True, exist_ok=True)
        attachment_path = attachment_dir / "att-1__notes.md"
        attachment_path.write_text("# hello\nworld\n", encoding="utf-8")

        outcome = await service.dispatch_user_message(
            source="api",
            user_id="u1",
            message="",
            session_id="session-for-u1",
            client_turn_id="turn-client-1",
            attachments=[
                {
                    "kind": "text_file",
                    "attachment_id": "att-1",
                    "original_name": "notes.md",
                    "mime_type": "text/markdown",
                    "size_bytes": attachment_path.stat().st_size,
                    "storage_path": str(attachment_path),
                    "sha256": "sha",
                    "parse_status": "pending",
                }
            ],
        )

        assert outcome.success is True
        stored_attachment = chat_store.created_turns[0]["attachment_payloads"][0]
        assert stored_attachment["parse_status"] == "parsed"
        assert stored_attachment["derived_text_excerpt"] == "# hello\nworld\n"
        assert Path(str(stored_attachment["derived_text_path"])).is_file()
        assert queue.commands[0].attachments[0]["parse_status"] == "parsed"
    finally:
        set_runtime_dir(original_runtime_base)


@pytest.mark.asyncio
async def test_dispatch_user_message_falls_back_to_session_workspace_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(
        service,
        "get_chat_read_service",
        lambda: _FakeChatReadService("/tmp/magi"),
    )

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="hello",
        session_id="session-for-u1",
        workspace_path=None,
    )

    assert outcome.success is True
    command = queue.commands[0]
    assert command.workspace_path == "/tmp/magi"


@pytest.mark.parametrize(
    "expected_message,locale",
    [
        pytest.param(
            "Message text or attachments are required.",
            "en",
            id="dispatch_user_message_rejects_empty_turn_without_text_or_attachments",
        ),
        pytest.param(
            "请输入消息或添加附件。",
            "zh-CN",
            id="dispatch_user_message_rejects_empty_turn_in_zh_cn",
        ),
    ],
)
@pytest.mark.asyncio
async def test_dispatch_rejects_empty_turn_in_requested_language(
    monkeypatch: pytest.MonkeyPatch, expected_message, locale
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    with language_context(locale):
        outcome = await service.dispatch_user_message(
            source="api", user_id="u1", message="   ", session_id="session-for-u1", attachments=[]
        )
    assert outcome.success is False
    assert outcome.error_message == expected_message
    assert queue.commands == []


@pytest.mark.asyncio
async def test_dispatch_user_message_returns_publish_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FailingRuntimeCommandQueue(_FakeRuntimeCommandQueue):
        async def schedule_user_message(self, command) -> UserMessageScheduleResult:
            raise RuntimeError("boom")

    queue = _FailingRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)

    outcome = await service.dispatch_user_message(
        source="websocket",
        ingress_origin=EndpointRef(None, "chat_sse", "session-for-u1"),
        user_id="u1",
        message="hello",
        session_id="session-for-u1",
    )

    assert outcome.success is False
    assert outcome.error_code == dispatch_errors.RUNTIME_COMMAND_QUEUE_ENQUEUE_FAILED


@pytest.mark.asyncio
async def test_dispatch_user_message_preserves_explicit_session_turn_and_runtime_namespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)

    outcome = await service.dispatch_user_message(
        source="websocket",
        ingress_origin=EndpointRef(None, "chat_sse", "explicit-session"),
        user_id="u1",
        message="hello",
        session_id="explicit-session",
        client_turn_id="turn-client-1",
        runtime_namespace=" telegram ",
    )

    assert outcome.success is True
    assert outcome.session_id == "explicit-session"
    assert outcome.turn_id == "turn-client-1"
    command = queue.commands[0]
    assert command.session_id == "explicit-session"
    assert command.turn_id == "turn-client-1"
    assert command.runtime_namespace == "telegram"


@pytest.mark.asyncio
async def test_dispatch_user_message_rejects_missing_session_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="hello",
        session_id=None,
    )

    assert outcome.success is False
    assert outcome.error_code == dispatch_errors.SESSION_ID_REQUIRED
    assert queue.commands == []


@pytest.mark.asyncio
async def test_dispatch_user_message_returns_chat_persist_failure_before_enqueue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FailingChatStore(_FakeChatStore):
        async def create_user_turn_once(
            self,
            *,
            session_id: str,
            user_id: str,
            turn_id: str,
            message_text: str,
            attachment_payloads: list[dict[str, object]] | None = None,
            message_payload: dict[str, object] | None = None,
            created_at_ms: int,
            reply_to_message_id: str | None = None,
            persona_id: str | None = None,
            runtime_envelope: dict[str, object],
            request_fingerprint: str,
        ) -> CreateUserTurnResult:
            _ = (
                attachment_payloads,
                message_payload,
                reply_to_message_id,
                persona_id,
                runtime_envelope,
                request_fingerprint,
            )
            raise RuntimeError("persist failed")

    queue = _FakeRuntimeCommandQueue()
    chat_store = _FailingChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="hello",
        session_id="session-for-u1",
    )

    assert outcome.success is False
    assert outcome.error_code == dispatch_errors.CHAT_STORE_PERSIST_FAILED
    assert queue.commands == []


@pytest.mark.asyncio
async def test_dispatch_and_clear_share_one_linear_boundary_without_partial_turns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BoundaryRuntimeCommandQueue(_FakeRuntimeCommandQueue):
        def __init__(self) -> None:
            super().__init__()
            self._barrier = AsyncOperationBarrier()
            self.generation = 0

        @asynccontextmanager
        async def user_message_operation(self):  # type: ignore[no-untyped-def]
            async with self._barrier.operation():
                yield

        @asynccontextmanager
        async def user_message_clear_boundary(self):  # type: ignore[no-untyped-def]
            async with self._barrier.exclusive():
                yield

        async def advance_user_message_generation_and_purge(self) -> tuple[int, int]:
            self.generation += 1
            purged = len(self.commands)
            self.commands.clear()
            return self.generation, purged

    memory_barrier = AsyncOperationBarrier()
    projection_started = asyncio.Event()
    projection_release = asyncio.Event()

    class _BlockingProjector(_FakeChatProjector):
        async def project_user_message(self, **kwargs):  # type: ignore[no-untyped-def]
            async with memory_barrier.operation():
                self.user_messages.append(dict(kwargs))
                projection_started.set()
                await projection_release.wait()

    queue = _BoundaryRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    chat_projector = _BlockingProjector()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: chat_projector)

    dispatch_task = asyncio.create_task(
        service.dispatch_user_message(
            source="api",
            user_id="u1",
            message="clear me atomically",
            session_id="session-for-u1",
        )
    )
    await asyncio.wait_for(projection_started.wait(), timeout=1)
    assert len(chat_store.created_turns) == 1
    assert len(chat_projector.user_messages) == 1
    assert queue.commands == []

    clear_waiting = asyncio.Event()
    clear_entered = asyncio.Event()

    async def _clear() -> None:
        clear_waiting.set()
        async with queue.user_message_clear_boundary():
            clear_entered.set()
            await queue.advance_user_message_generation_and_purge()
            async with memory_barrier.exclusive():
                chat_store.created_turns.clear()
                chat_projector.user_messages.clear()

    clear_task = asyncio.create_task(_clear())
    await asyncio.wait_for(clear_waiting.wait(), timeout=1)
    await asyncio.sleep(0)
    assert not clear_entered.is_set()

    projection_release.set()
    outcome, _ = await asyncio.wait_for(
        asyncio.gather(dispatch_task, clear_task),
        timeout=2,
    )

    assert outcome.success is True
    assert chat_store.created_turns == []
    assert chat_projector.user_messages == []
    assert queue.commands == []


@pytest.mark.asyncio
async def test_dispatch_started_during_clear_waits_and_is_fully_preserved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BoundaryRuntimeCommandQueue(_FakeRuntimeCommandQueue):
        def __init__(self) -> None:
            super().__init__()
            self._barrier = AsyncOperationBarrier()

        @asynccontextmanager
        async def user_message_operation(self):  # type: ignore[no-untyped-def]
            async with self._barrier.operation():
                yield

        @asynccontextmanager
        async def user_message_clear_boundary(self):  # type: ignore[no-untyped-def]
            async with self._barrier.exclusive():
                yield

    queue = _BoundaryRuntimeCommandQueue()
    chat_store = _FakeChatStore()
    chat_projector = _FakeChatProjector()
    clear_entered = asyncio.Event()
    clear_release = asyncio.Event()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: chat_projector)

    async def _hold_clear() -> None:
        async with queue.user_message_clear_boundary():
            clear_entered.set()
            await clear_release.wait()

    clear_task = asyncio.create_task(_hold_clear())
    await asyncio.wait_for(clear_entered.wait(), timeout=1)
    dispatch_task = asyncio.create_task(
        service.dispatch_user_message(
            source="api",
            user_id="u1",
            message="keep me completely",
            session_id="session-for-u1",
        )
    )
    await asyncio.sleep(0)
    assert chat_store.created_turns == []
    assert chat_projector.user_messages == []
    assert queue.commands == []

    clear_release.set()
    await asyncio.wait_for(clear_task, timeout=1)
    outcome = await asyncio.wait_for(dispatch_task, timeout=1)

    assert outcome.success is True
    assert len(chat_store.created_turns) == 1
    assert len(chat_projector.user_messages) == 1
    assert len(queue.commands) == 1


@pytest.mark.asyncio
async def test_same_turn_retry_completes_enqueue_without_duplicate_delivery(
    monkeypatch: pytest.MonkeyPatch,
    runtime_paths_with_schema,
) -> None:
    from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore
    from magi.personality.bootstrap_service import BootstrapDialogueService

    class _FailOnceQueue(_FakeRuntimeCommandQueue):
        def __init__(self) -> None:
            super().__init__()
            self.attempts = 0

        async def schedule_user_message(self, command) -> UserMessageScheduleResult:
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("temporary enqueue failure")
            return await super().schedule_user_message(command)

    class _GrowthEngine:
        def __init__(self) -> None:
            self.milestones: list[SimpleNamespace] = []

        async def get_milestones(self, **kwargs):  # type: ignore[no-untyped-def]
            _ = kwargs
            return list(self.milestones)

        async def record_milestone(self, **kwargs):  # type: ignore[no-untyped-def]
            self.milestones.append(SimpleNamespace(metadata=dict(kwargs.get("metadata") or {})))

    queue = _FailOnceQueue()
    chat_store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    chat_projector = _FakeChatProjector()
    growth = _GrowthEngine()
    notifier = _FakeChatMessageNotifier()

    async def _active_persona_id() -> str:
        return "persona-active"

    async def _growth_engine():
        return growth

    async def _projection_confirmed(*, message_id: str, **context: object) -> bool:
        _ = message_id, context
        return True

    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: chat_projector)
    monkeypatch.setattr(ingress_delivery, "get_chat_message_notifier", lambda: notifier)
    monkeypatch.setattr(
        turn_projection,
        "wait_for_chat_memory_projection",
        _projection_confirmed,
    )
    monkeypatch.setattr(ingress_receipts, "_resolve_active_persona_id", _active_persona_id)
    monkeypatch.setattr(
        "magi.personality.active_persona.get_current_personality",
        lambda: "test-persona",
    )
    monkeypatch.setattr(
        "magi.personality.bootstrap_service.get_shared_growth_engine",
        _growth_engine,
    )

    request = {
        "source": "api",
        "user_id": "u1",
        "message": "我最近失恋了，你能陪我聊聊吗？",
        "session_id": "session-first-context",
        "client_turn_id": "turn-first-context",
        "interaction_kind": "first_context_story",
        "first_context": {
            "question_id": "recent_feeling",
            "question_text": "最近有哪件小事，让你心情有一点变化？",
        },
    }

    first = await service.dispatch_user_message(**request)
    assert first.success is False
    assert first.error_code == dispatch_errors.RUNTIME_COMMAND_QUEUE_ENQUEUE_FAILED
    assert growth.milestones == []
    assert notifier.upserts == []

    second = await service.dispatch_user_message(**request)
    assert notifier.upserts == [
        {
            "user_id": "u1",
            "session_id": "session-first-context",
            "message_id": second.message_id,
        }
    ]
    third = await service.dispatch_user_message(**request)

    assert second.success is True
    assert third.success is True
    assert second.message_id == third.message_id
    assert len(chat_projector.user_messages) == 1
    assert len(queue.commands) == 1
    assert queue.attempts == 2
    assert queue.commands[0].correlation_id == f"user_message:{second.message_id}"
    assert len(notifier.upserts) == 2
    assert notifier.upserts[1] == notifier.upserts[0]
    assert len(growth.milestones) == 1
    bootstrap = BootstrapDialogueService(growth_engine=growth)  # type: ignore[arg-type]
    assert (
        await bootstrap.needs_bootstrap_init(
            "test-persona",
            persona_id="persona-active",
        )
        is False
    )

    with sqlite3.connect(runtime_paths_with_schema.chat_db_path) as db:
        assert db.execute(
            "SELECT COUNT(*) FROM chat_messages WHERE turn_id = ? AND role = 'user'",
            ("turn-first-context",),
        ).fetchone() == (1,)
        assert db.execute(
            """
            SELECT projection_completed, delivery_attempt_no,
                   delivery_state, current_command_id
            FROM chat_user_turn_delivery
            WHERE turn_id = ?
            """,
            ("turn-first-context",),
        ).fetchone() == (1, 0, "queued", 1)


@pytest.mark.asyncio
async def test_same_turn_retry_skips_hook_and_attachment_preparation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from magi_plugin_sdk.hooks import HookDecision

    class _FailOnceQueue(_FakeRuntimeCommandQueue):
        def __init__(self) -> None:
            super().__init__()
            self.attempts = 0

        async def schedule_user_message(self, command) -> UserMessageScheduleResult:
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("temporary enqueue failure")
            return await super().schedule_user_message(command)

    queue = _FailOnceQueue()
    store = _FakeChatStore()
    hook_calls = 0
    attachment_prepare_calls = 0

    async def _modify_hook(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal hook_calls
        _ = (args, kwargs)
        hook_calls += 1
        return HookDecision.modify(user_message=f"hooked-{hook_calls}")

    async def _prepare_attachments(**kwargs):  # type: ignore[no-untyped-def]
        nonlocal attachment_prepare_calls
        attachment_prepare_calls += 1
        return [
            {
                **dict(item),
                "prepared_once": attachment_prepare_calls,
            }
            for item in kwargs["attachments"]
        ]

    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(service, "_prepare_runtime_attachments", _prepare_attachments)
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", _modify_hook)

    request = {
        "source": "api",
        "user_id": "u1",
        "message": "raw input",
        "session_id": "session-hook-retry",
        "client_turn_id": "turn-hook-retry",
        "attachments": [{"kind": "file", "attachment_id": "attachment-1"}],
    }
    first = await service.dispatch_user_message(**request)
    second = await service.dispatch_user_message(**request)

    assert first.error_code == dispatch_errors.RUNTIME_COMMAND_QUEUE_ENQUEUE_FAILED
    assert second.success is True
    assert hook_calls == 1
    assert attachment_prepare_calls == 1
    assert queue.attempts == 2
    assert queue.commands[0].message == "hooked-1"
    assert queue.commands[0].attachments[0]["prepared_once"] == 1


@pytest.mark.asyncio
async def test_existing_turn_retry_bypasses_new_pending_ask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FailRuntimeStageOnceStore(_FakeChatStore):
        def __init__(self) -> None:
            super().__init__()
            self.runtime_stage_attempts = 0

        async def mark_user_turn_delivery_queued(
            self,
            *,
            turn_id: str,
            delivery_attempt_no: int,
            command_id: int,
            updated_at_ms: int,
        ) -> bool:
            self.runtime_stage_attempts += 1
            if self.runtime_stage_attempts == 1:
                raise RuntimeError("temporary runtime-stage failure")
            return await super().mark_user_turn_delivery_queued(
                turn_id=turn_id,
                delivery_attempt_no=delivery_attempt_no,
                command_id=command_id,
                updated_at_ms=updated_at_ms,
            )

    queue = _FakeRuntimeCommandQueue()
    store = _FailRuntimeStageOnceStore()
    broker = _FakeControlInteractionBroker()
    active_ask: _FakeAskState | None = None

    class _DynamicControlSessionStore:
        def ask_state(self, session_id: str) -> _FakeAskState | None:
            _ = session_id
            return active_ask

    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(
        ingress_interactions,
        "resolve_control_session_store",
        lambda: _DynamicControlSessionStore(),
    )
    monkeypatch.setattr(ingress_interactions, "resolve_control_interaction_broker", lambda: broker)

    request = {
        "source": "api",
        "user_id": "u1",
        "message": "original user message",
        "session_id": "session-pending-ask-retry",
        "client_turn_id": "turn-pending-ask-retry",
    }
    first = await service.dispatch_user_message(**request)
    active_ask = _FakeAskState(request_id="ask-created-by-runtime")
    second = await service.dispatch_user_message(**request)

    assert first.error_code == dispatch_errors.CHAT_STORE_PERSIST_FAILED
    assert second.success is True
    assert second.handled_as is None
    assert store.runtime_stage_attempts == 2
    assert len(queue.commands) == 1
    assert broker.resolutions == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changed_field", "changed_value"),
    [
        ("attachments", [{"kind": "file", "attachment_id": "attachment-2"}]),
        ("workspace_path", "/workspace/two"),
        ("metadata", {"custom": "two"}),
        ("delivery_targets", (EndpointRef("phone", "telegram", "owner"),)),
    ],
)
async def test_same_turn_retry_rejects_caller_owned_input_drift(
    monkeypatch: pytest.MonkeyPatch,
    changed_field: str,
    changed_value: object,
) -> None:
    class _FailingQueue(_FakeRuntimeCommandQueue):
        async def schedule_user_message(self, command) -> UserMessageScheduleResult:
            _ = command
            raise RuntimeError("leave persisted turn incomplete")

    async def _prepare_attachments(**kwargs):  # type: ignore[no-untyped-def]
        return [dict(item) for item in kwargs["attachments"]]

    queue = _FailingQueue()
    store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(service, "_prepare_runtime_attachments", _prepare_attachments)

    first_request: dict[str, object] = {
        "source": "api",
        "user_id": "u1",
        "message": "same text",
        "session_id": "session-request-drift",
        "client_turn_id": "turn-request-drift",
        "attachments": [{"kind": "file", "attachment_id": "attachment-1"}],
        "workspace_path": "/workspace/one",
        "metadata": {"custom": "one"},
    }
    second_request = dict(first_request)
    second_request[changed_field] = changed_value

    first = await service.dispatch_user_message(**first_request)  # type: ignore[arg-type]
    second = await service.dispatch_user_message(**second_request)  # type: ignore[arg-type]

    assert first.error_code == dispatch_errors.RUNTIME_COMMAND_QUEUE_ENQUEUE_FAILED
    assert second.success is False
    assert second.error_code == dispatch_errors.CHAT_TURN_CONFLICT


@pytest.mark.asyncio
async def test_runtime_stage_retry_restores_canonical_scheduling_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _StrictQueue(_FakeRuntimeCommandQueue):
        async def schedule_user_message(self, command) -> UserMessageScheduleResult:
            for index, existing in enumerate(self.commands, start=1):
                if existing.correlation_id != command.correlation_id:
                    continue
                if existing.to_payload() != command.to_payload():
                    raise ValueError("same correlation received a different payload")
                return UserMessageScheduleResult(UserMessageScheduleOutcome.EXISTING, index, command.delivery_attempt_no)
            return await super().schedule_user_message(command)

    class _FailRuntimeStageOnceStore(_FakeChatStore):
        def __init__(self) -> None:
            super().__init__()
            self.runtime_stage_attempts = 0

        async def mark_user_turn_delivery_queued(
            self,
            *,
            turn_id: str,
            delivery_attempt_no: int,
            command_id: int,
            updated_at_ms: int,
        ) -> bool:
            self.runtime_stage_attempts += 1
            if self.runtime_stage_attempts == 1:
                raise RuntimeError("temporary runtime-stage failure")
            return await super().mark_user_turn_delivery_queued(
                turn_id=turn_id,
                delivery_attempt_no=delivery_attempt_no,
                command_id=command_id,
                updated_at_ms=updated_at_ms,
            )

    queue = _StrictQueue()
    store = _FailRuntimeStageOnceStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)

    base_request = {
        "source": "api",
        "user_id": "u1",
        "message": "same text",
        "session_id": "session-scheduling-retry",
        "client_turn_id": "turn-scheduling-retry",
    }
    first = await service.dispatch_user_message(
        **base_request,
        metadata={
            "l2_batch_owner": "bootstrap:old",
            "l2_batch_max_wait_seconds": 1.0,
        },
    )
    second = await service.dispatch_user_message(
        **base_request,
        metadata={
            "l2_batch_owner": "bootstrap:new",
            "l2_batch_max_wait_seconds": 2.0,
        },
    )

    assert first.error_code == dispatch_errors.CHAT_STORE_PERSIST_FAILED
    assert second.success is True
    assert store.runtime_stage_attempts == 2
    assert len(queue.commands) == 1
    assert queue.commands[0].metadata["l2_batch_owner"] == "bootstrap:old"
    assert queue.commands[0].metadata["l2_batch_max_wait_seconds"] == 1.0


@pytest.mark.asyncio
async def test_contending_ingress_requests_persist_and_dispatch_one_envelope(
    monkeypatch, runtime_paths_with_schema
):
    import json
    from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore
    from magi.events.runtime_queue import SQLiteRuntimeCommandQueue
    from magi.events.contracts import RuntimeCommandType

    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    queue = SQLiteRuntimeCommandQueue(db_path=str(runtime_paths_with_schema.message_queue_db_path))
    await queue.start()
    projector = _FakeChatProjector()
    entered, release, both_waiting = asyncio.Event(), asyncio.Event(), asyncio.Event()
    create = store.create_user_turn_once
    lock = service.chat_session_mutation
    lock_attempts = 0

    async def held_create(**kwargs):
        entered.set()
        await release.wait()
        return await create(**kwargs)

    @asynccontextmanager
    async def observe_lock(turn_id):
        nonlocal lock_attempts
        lock_attempts += 1
        if lock_attempts == 2:
            both_waiting.set()
        async with lock(turn_id):
            yield

    monkeypatch.setattr(store, "create_user_turn_once", held_create)
    monkeypatch.setattr(service, "chat_session_mutation", observe_lock)
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: projector)
    request = {
        "source": "api",
        "user_id": "u1",
        "message": "same text",
        "session_id": "session-concurrent-conflict",
        "client_turn_id": "turn-concurrent-conflict",
    }
    tasks = []
    try:
        async with asyncio.timeout(5):
            tasks.append(
                asyncio.create_task(
                    service.dispatch_user_message(**request, metadata={"variant": "a"})
                )
            )
            await entered.wait()
            tasks.append(
                asyncio.create_task(
                    service.dispatch_user_message(**request, metadata={"variant": "b"})
                )
            )
            await both_waiting.wait()
            assert not any(task.done() for task in tasks)
            release.set()
            outcomes = await asyncio.gather(*tasks)
        winners = [outcome for outcome in outcomes if outcome.success]
        assert len(winners) == 1
        assert [outcome.error_code for outcome in outcomes if not outcome.success] == [
            dispatch_errors.CHAT_TURN_CONFLICT
        ]
        with sqlite3.connect(store.db_path) as db:
            assert db.execute(
                "SELECT message_id, content_text FROM chat_messages WHERE turn_id = ? AND role = 'user'",
                (request["client_turn_id"],),
            ).fetchall() == [(winners[0].message_id, "same text")]
            rows = db.execute(
                "SELECT runtime_envelope_json FROM chat_user_turn_delivery WHERE turn_id = ?",
                (request["client_turn_id"],),
            ).fetchall()
        assert len(rows) == 1
        winner_metadata = json.loads(rows[0][0])["metadata"]
        assert winner_metadata["variant"] in {"a", "b"}
        assert len(projector.user_messages) == 1
        assert projector.user_messages[0]["message_id"] == winners[0].message_id
        assert (await queue.get_stats())["pending_count"] == 1
        claimed = await queue.claim_next(
            consumer_name="test", command_types=(RuntimeCommandType.USER_MESSAGE,)
        )
        assert claimed is not None
        assert claimed.as_user_message().metadata == winner_metadata
        assert claimed.as_user_message().turn_id == request["client_turn_id"]
    finally:
        release.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await queue.stop()
        await store.shutdown()


@pytest.mark.asyncio
async def test_concurrent_same_first_context_turn_records_one_bootstrap_start(
    monkeypatch: pytest.MonkeyPatch,
    runtime_paths_with_schema,
    _default_chat_projector,
) -> None:
    from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore
    from magi.events.runtime_queue import SQLiteRuntimeCommandQueue
    from magi.personality.growth_memory import GrowthMemoryEngine, MilestoneType

    queue = SQLiteRuntimeCommandQueue(db_path=str(runtime_paths_with_schema.message_queue_db_path))
    await queue.start()
    chat_store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    growth = GrowthMemoryEngine(str(runtime_paths_with_schema.growth_db_path))
    notifier = _FakeChatMessageNotifier()

    async def _active_persona_id() -> str:
        return "persona-active"

    async def _growth_engine():
        return growth

    async def _projection_confirmed(*, message_id: str, **context: object) -> bool:
        _ = message_id, context
        return True

    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat_store)
    monkeypatch.setattr(ingress_delivery, "get_chat_message_notifier", lambda: notifier)
    monkeypatch.setattr(
        turn_projection,
        "wait_for_chat_memory_projection",
        _projection_confirmed,
    )
    monkeypatch.setattr(ingress_receipts, "_resolve_active_persona_id", _active_persona_id)
    monkeypatch.setattr(
        "magi.personality.active_persona.get_current_personality",
        lambda: "test-persona",
    )
    monkeypatch.setattr(
        "magi.personality.bootstrap_service.get_shared_growth_engine",
        _growth_engine,
    )

    request = {
        "source": "api",
        "user_id": "u1",
        "message": "最近开始每天晚饭后散步。",
        "session_id": "session-concurrent-first-context",
        "client_turn_id": "turn-concurrent-first-context",
        "interaction_kind": "first_context_story",
        "first_context": {
            "question_id": "recent_feeling",
            "question_text": "最近有哪件小事，让你心情有一点变化？",
        },
    }

    try:
        outcomes = await asyncio.gather(
            service.dispatch_user_message(**request),
            service.dispatch_user_message(**request),
        )

        assert all(outcome.success for outcome in outcomes)
        assert outcomes[0].message_id == outcomes[1].message_id
        milestones = await growth.get_milestones(
            milestone_type=MilestoneType.BOOTSTRAP_STARTED,
        )
        assert len(milestones) == 1
        assert milestones[0].metadata["message_id"] == outcomes[0].message_id
        stats = await queue.get_stats()
        assert stats["pending_count"] == 1
        assert len(_default_chat_projector.user_messages) == 1
        with sqlite3.connect(runtime_paths_with_schema.chat_db_path) as db:
            assert db.execute(
                """
                SELECT COUNT(*)
                FROM chat_messages
                WHERE turn_id = ? AND role = 'user'
                """,
                (request["client_turn_id"],),
            ).fetchone() == (1,)
    finally:
        await queue.stop()


@pytest.mark.asyncio
async def test_projection_failure_is_retried_before_runtime_enqueue(
    monkeypatch: pytest.MonkeyPatch,
    runtime_paths_with_schema,
) -> None:
    from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore

    class _FailOnceProjector(_FakeChatProjector):
        def __init__(self) -> None:
            super().__init__()
            self.attempts = 0

        async def project_user_message(self, **kwargs):  # type: ignore[no-untyped-def]
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("temporary projection failure")
            await super().project_user_message(**kwargs)

    queue = _FakeRuntimeCommandQueue()
    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    projector = _FailOnceProjector()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: projector)

    async def _skip_bootstrap_mark(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    async def _projection_confirmed(*, message_id: str, **context: object) -> bool:
        return any(row["message_id"] == message_id for row in projector.user_messages)

    monkeypatch.setattr(service, "_mark_first_context_bootstrap_started", _skip_bootstrap_mark)
    monkeypatch.setattr(
        turn_projection,
        "wait_for_chat_memory_projection",
        _projection_confirmed,
    )

    request = {
        "source": "api",
        "user_id": "u1",
        "message": "还行",
        "session_id": "session-projection-retry",
        "client_turn_id": "turn-projection-retry",
        "interaction_kind": "first_context_story",
        "first_context": {
            "question_id": "recent_feeling",
            "question_text": "最近有哪件小事，让你心情有一点变化？",
        },
    }
    first = await service.dispatch_user_message(**request)
    assert first.error_code == ingress_delivery.CHAT_PROJECTION_FAILED
    assert queue.commands == []
    assert projector.user_messages == []
    second = await service.dispatch_user_message(**request)
    third = await service.dispatch_user_message(**request)

    assert first.error_code == ingress_delivery.CHAT_PROJECTION_FAILED
    assert second.success is True
    assert third.success is True
    assert projector.attempts == 2
    assert len(projector.user_messages) == 1
    assert len(queue.commands) == 1


@pytest.mark.asyncio
async def test_ordinary_chat_remains_available_without_chat_projector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(
        ingress_delivery,
        "get_chat_projector",
        lambda: (_ for _ in ()).throw(RuntimeError("projector disabled")),
    )

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="hello",
        session_id="session-no-projector",
        client_turn_id="turn-no-projector",
    )

    assert outcome.success is True
    assert len(queue.commands) == 1
    assert store.delivery_by_id["turn-no-projector"] == {
        "projection_completed": False,
        "delivery_attempt_no": 0,
        "delivery_state": "queued",
        "current_command_id": 1,
    }


@pytest.mark.asyncio
async def test_stage_mark_retry_uses_the_l1_receipt_without_republishing(
    monkeypatch: pytest.MonkeyPatch,
    runtime_paths_with_schema,
) -> None:
    from magi.chat.projector import ChatProjector
    from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore
    from magi.memory.event_translation import translate

    l1 = build_l1_store(
        db_path=str(runtime_paths_with_schema.l1_memory_db_path), vector_enabled=False,
    )
    await l1.initialize()
    monkeypatch.setattr(projection_confirmation, "_resolve_projection_memory", lambda: _confirmation_memory(l1=l1, l2=None))
    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: layer == "l1")

    class _CollectingBus:
        def __init__(self) -> None:
            self.events: list[object] = []

        async def publish(self, event) -> bool:  # type: ignore[no-untyped-def]
            self.events.append(event)
            await l1.store(translate(event))
            return True

    queue = _FakeRuntimeCommandQueue()
    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    bus = _CollectingBus()
    projector = ChatProjector(event_bus=bus)
    original_mark = store.mark_user_turn_projection_completed
    mark_attempts = 0

    async def _fail_mark_once(*, turn_id: str, updated_at_ms: int) -> None:
        nonlocal mark_attempts
        mark_attempts += 1
        if mark_attempts == 1:
            raise RuntimeError("temporary delivery-state failure")
        await original_mark(turn_id=turn_id, updated_at_ms=updated_at_ms)

    monkeypatch.setattr(store, "mark_user_turn_projection_completed", _fail_mark_once)
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: projector)

    request = {
        "source": "api",
        "user_id": "u1",
        "message": "I like jazz.",
        "session_id": "session-stage-retry",
        "client_turn_id": "turn-stage-retry",
    }
    first = await service.dispatch_user_message(**request)
    second = await service.dispatch_user_message(**request)
    third = await service.dispatch_user_message(**request)

    assert first.error_code == dispatch_errors.CHAT_STORE_PERSIST_FAILED
    assert second.success is True
    assert third.success is True
    assert mark_attempts == 2
    assert len(queue.commands) == 1
    assert len(bus.events) == 1
    assert first.message_id == second.message_id == third.message_id
    with sqlite3.connect(runtime_paths_with_schema.l1_memory_db_path) as db:
        assert db.execute(
            "SELECT COUNT(*) FROM fact_events WHERE idempotency_key = ?",
            (second.message_id,),
        ).fetchone() == (1,)


def _confirmation_memory(*, l1, l2):
    return SimpleNamespace(l1=l1, l2=l2, _chat_projection_has_forget_receipt=AsyncMock(return_value=False))


@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "receipt"), [
    ("记住我不吃香菜", False),
    ("记住这件事：我不吃香菜", True),
])
async def test_remember_waits_for_the_first_projection_before_queueing(
    monkeypatch, runtime_paths_with_schema, message, receipt,
):
    from magi.chat.projector import ChatProjector
    from magi.chat.storage.sqlite_store import SqliteChatRepository
    from magi.memory.event_translation import translate

    chat = SqliteChatRepository(db_path=str(runtime_paths_with_schema.chat_db_path))
    l1 = build_l1_store(db_path=str(runtime_paths_with_schema.l1_memory_db_path), vector_enabled=False)
    writes = []
    async def delayed_projection(event):
        await asyncio.sleep(0.03)
        await l1.store(translate(event))

    class Bus:
        async def publish(self, event):
            writes.append(asyncio.create_task(delayed_projection(event)))
            return True

    queue = _FakeRuntimeCommandQueue()
    enqueue = queue.schedule_user_message
    async def enqueue_after_save(command):
        assert len(writes) == 1 and writes[0].done()
        return await enqueue(command)

    monkeypatch.setattr(queue, "schedule_user_message", enqueue_after_save)
    monkeypatch.setattr(service, "get_chat_store", lambda: chat)
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: ChatProjector(event_bus=Bus()))
    monkeypatch.setattr(projection_confirmation, "_resolve_projection_memory", lambda: _confirmation_memory(l1=l1, l2=None))
    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: layer == "l1")
    try:
        response = await service.dispatch_user_message(source="api", user_id="u1",
            session_id="session-save", message=message)
        assert response.success
        active = await l1.query_events(user_id="u1", source_item_id=response.message_id)
        assert len(active) == 1 and active[0]["content"] == message
        metadata = active[0]["metadata_json"]
        assert metadata.get("explicit_memory", False) is receipt
        assert "memory request" in metadata["projection"]["retrieval_terms"]
    finally:
        await asyncio.gather(*writes)
        await chat.shutdown()


class _ProjectionConfirmationL1:
    def __init__(self, *, event_id: str | None, memory_event: object | None) -> None:
        self.event_id = event_id
        self.memory_event = memory_event

    async def find_event_id_by_idempotency(self, **kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return self.event_id

    async def get_memory_event(self, event_id: str):  # type: ignore[no-untyped-def]
        _ = event_id
        return self.memory_event


class _ProjectionConfirmationL2:
    def __init__(self, results: list[bool]) -> None:
        self.results = list(results)
        self.calls = 0

    async def has_projection_job(self, *, event_id: str) -> bool:
        _ = event_id
        self.calls += 1
        if len(self.results) > 1:
            return self.results.pop(0)
        return self.results[0]


@pytest.mark.asyncio
async def test_first_context_projection_confirms_l1_for_policy_skip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    l1 = _ProjectionConfirmationL1(event_id="event-1", memory_event=object())
    l2 = _ProjectionConfirmationL2([False])
    memory = _confirmation_memory(l1=l1, l2=l2)
    monkeypatch.setattr(projection_confirmation, "_resolve_projection_memory", lambda: memory)
    monkeypatch.setattr(
        projection_confirmation,
        "_event_requires_l2_projection",
        lambda event: False,
    )
    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: True)

    assert await projection_confirmation.wait_for_chat_memory_projection(
        message_id="message-1", user_id="u1", session_id="s1", turn_id="t1", accepted_at=1.0,
    ) is True
    assert l2.calls == 0


@pytest.mark.asyncio
async def test_first_context_projection_waits_for_durable_l2_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    l1 = _ProjectionConfirmationL1(event_id="event-1", memory_event=object())
    l2 = _ProjectionConfirmationL2([False, True])
    memory = _confirmation_memory(l1=l1, l2=l2)
    monkeypatch.setattr(projection_confirmation, "_resolve_projection_memory", lambda: memory)
    monkeypatch.setattr(
        projection_confirmation,
        "_event_requires_l2_projection",
        lambda event: True,
    )
    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: True)
    monkeypatch.setattr(
        projection_confirmation,
        "_FIRST_CONTEXT_PROJECTION_CONFIRM_INTERVAL_SECONDS",
        0,
    )

    assert await projection_confirmation.wait_for_chat_memory_projection(
        message_id="message-1", user_id="u1", session_id="s1", turn_id="t1", accepted_at=1.0,
    ) is True
    assert l2.calls == 2


@pytest.mark.asyncio
async def test_first_context_projection_does_not_accept_l1_only_for_self_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    l1 = _ProjectionConfirmationL1(event_id="event-1", memory_event=object())
    l2 = _ProjectionConfirmationL2([False])
    memory = _confirmation_memory(l1=l1, l2=l2)
    monkeypatch.setattr(projection_confirmation, "_resolve_projection_memory", lambda: memory)
    monkeypatch.setattr(
        projection_confirmation,
        "_event_requires_l2_projection",
        lambda event: True,
    )
    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: True)
    monkeypatch.setattr(
        projection_confirmation,
        "_FIRST_CONTEXT_PROJECTION_CONFIRM_TIMEOUT_SECONDS",
        0,
    )

    assert await projection_confirmation.wait_for_chat_memory_projection(
        message_id="message-1", user_id="u1", session_id="s1", turn_id="t1", accepted_at=1.0,
    ) is False

    l2.results = [True]
    assert await projection_confirmation.wait_for_chat_memory_projection(
        message_id="message-1", user_id="u1", session_id="s1", turn_id="t1", accepted_at=1.0,
    ) is True


@pytest.mark.asyncio
async def test_first_context_projection_only_skips_explicitly_disabled_layers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        projection_confirmation,
        "_resolve_projection_memory",
        lambda: (_ for _ in ()).throw(RuntimeError("memory unavailable")),
    )
    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: False)
    assert await projection_confirmation.wait_for_chat_memory_projection(
        message_id="message-1", user_id="u1", session_id="s1", turn_id="t1", accepted_at=1.0,
    ) is True

    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: True)
    assert await projection_confirmation.wait_for_chat_memory_projection(
        message_id="message-1", user_id="u1", session_id="s1", turn_id="t1", accepted_at=1.0,
    ) is False

    l1 = _ProjectionConfirmationL1(event_id="event-1", memory_event=object())
    monkeypatch.setattr(
        projection_confirmation,
        "_resolve_projection_memory",
        lambda: _confirmation_memory(l1=l1, l2=None),
    )
    monkeypatch.setattr(
        projection_confirmation,
        "_event_requires_l2_projection",
        lambda event: True,
    )
    monkeypatch.setattr(
        projection_confirmation,
        "_memory_layer_enabled",
        lambda layer: False if layer == "l2" else True,
    )
    assert await projection_confirmation.wait_for_chat_memory_projection(
        message_id="message-1", user_id="u1", session_id="s1", turn_id="t1", accepted_at=1.0,
    ) is True


@pytest.mark.asyncio
async def test_first_context_projection_policy_error_stays_retriable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    store = _FakeChatStore()
    l1 = _ProjectionConfirmationL1(event_id="event-1", memory_event=object())
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(
        projection_confirmation,
        "_resolve_projection_memory",
        lambda: _confirmation_memory(l1=l1, l2=_ProjectionConfirmationL2([True])),
    )
    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: True)
    monkeypatch.setattr(
        projection_confirmation,
        "_event_requires_l2_projection",
        lambda event: (_ for _ in ()).throw(RuntimeError("classification failed")),
    )

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="I like jazz.",
        session_id="session-policy-error",
        client_turn_id="turn-policy-error",
        interaction_kind="first_context_story",
        first_context={
            "question_id": "recent_feeling",
            "question_text": "最近有哪件小事，让你心情有一点变化？",
        },
    )

    assert outcome.success is False
    assert outcome.error_code == ingress_delivery.CHAT_PROJECTION_FAILED
    assert store.delivery_by_id["turn-policy-error"]["projection_completed"] is False
    assert queue.commands == []


@pytest.mark.asyncio
async def test_guided_turn_waits_for_slow_cold_write_and_durable_job(monkeypatch):
    store, queue = _FakeChatStore(), _FakeRuntimeCommandQueue()
    l1 = _ProjectionConfirmationL1(event_id=None, memory_event=object())
    l2 = _ProjectionConfirmationL2([False, True])
    clock = 0.0

    async def advance(seconds):
        nonlocal clock
        assert not queue.commands
        clock += seconds
        if clock >= 1.6:
            l1.event_id = "event-1"

    monkeypatch.setattr(projection_confirmation, "time", SimpleNamespace(monotonic=lambda: clock))
    monkeypatch.setattr(projection_confirmation, "asyncio", SimpleNamespace(sleep=advance))
    monkeypatch.setattr(projection_confirmation, "_resolve_projection_memory", lambda: _confirmation_memory(l1=l1, l2=l2))
    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: True)
    monkeypatch.setattr(projection_confirmation, "_event_requires_l2_projection", lambda event: True)
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(service, "_mark_first_context_bootstrap_started", AsyncMock(return_value=None))
    reserve = Mock()
    monkeypatch.setattr(service, "reserve_foreground", reserve)
    outcome = await service.dispatch_user_message(
        source="api", user_id="u1", message="I like jazz.", session_id="session-cold",
        client_turn_id="turn-cold", interaction_kind="first_context_story",
        first_context={
            "question_id": "recent_feeling",
            "question_text": "What small thing recently changed your mood, even a little?",
        },
    )
    assert outcome.success and len(queue.commands) == 1
    assert 1.6 <= clock < 2.0 and l2.calls == 2
    reserve.assert_called_once_with(service.LLMScenario.CORE, ttl_seconds=5.0)


@pytest.mark.asyncio
async def test_first_context_async_publish_without_durable_l1_stays_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = _FakeRuntimeCommandQueue()
    store = _FakeChatStore()
    l1 = _ProjectionConfirmationL1(event_id=None, memory_event=None)
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(
        projection_confirmation,
        "_resolve_projection_memory",
        lambda: _confirmation_memory(l1=l1, l2=_ProjectionConfirmationL2([False])),
    )
    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: True)
    monkeypatch.setattr(ingress_delivery, "GUIDED_PROJECTION_TIMEOUT_SECONDS", 0)

    outcome = await service.dispatch_user_message(
        source="api",
        user_id="u1",
        message="I like jazz.",
        session_id="session-async-publish",
        client_turn_id="turn-async-publish",
        interaction_kind="first_context_story",
        first_context={
            "question_id": "recent_feeling",
            "question_text": "最近有哪件小事，让你心情有一点变化？",
        },
    )

    assert outcome.success is False
    assert outcome.error_code == ingress_delivery.CHAT_PROJECTION_FAILED
    assert store.delivery_by_id["turn-async-publish"]["projection_completed"] is False
    assert queue.commands == []


@pytest.mark.asyncio
async def test_first_context_republish_converges_to_one_l1_event_and_l2_job(
    monkeypatch: pytest.MonkeyPatch,
    runtime_paths_with_schema,
) -> None:
    from magi.chat.projector import ChatProjector
    from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore
    from magi.events.in_memory_backend import InMemoryMessageBusBackend
    from magi.memory.subscribers.memory_ingestion_subscriber import (
        MemoryIngestionSubscriber,
    )

    memory = build_memory_store(
        l1_db_path=str(runtime_paths_with_schema.l1_memory_db_path),
        memory_db_path=str(runtime_paths_with_schema.memory_db_path),
        persist_dir=str(runtime_paths_with_schema.memory_dir),
        enable_l0=False,
        enable_l1=True,
        enable_l2=True,
        enable_l3=False,
        enable_l4=False,
        l2_batch_flush_interval_seconds=60,
        scenario_llm_pool=None,
    )
    bus = InMemoryMessageBusBackend()
    subscriber = MemoryIngestionSubscriber(event_bus=bus, unified_memory=memory)
    await memory.initialize()
    bus.bind_memory_operation_epoch(memory.memory_operation_epoch)
    await bus.start()
    await subscriber.start()

    queue = _FakeRuntimeCommandQueue()
    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    projector = ChatProjector(event_bus=bus)
    original_mark = store.mark_user_turn_projection_completed
    mark_attempts = 0

    async def _fail_mark_once(*, turn_id: str, updated_at_ms: int) -> None:
        nonlocal mark_attempts
        mark_attempts += 1
        if mark_attempts == 1:
            raise RuntimeError("temporary delivery-state failure")
        await original_mark(turn_id=turn_id, updated_at_ms=updated_at_ms)

    async def _skip_bootstrap_mark(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(store, "mark_user_turn_projection_completed", _fail_mark_once)
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: projector)
    monkeypatch.setattr(projection_confirmation, "_resolve_projection_memory", lambda: memory)
    monkeypatch.setattr(projection_confirmation, "_memory_layer_enabled", lambda layer: True)
    # Cold tokenizer initialization can exceed the product's confirmation budget.
    # This test targets the later delivery-state failure and durable retry.
    monkeypatch.setattr(
        projection_confirmation,
        "_FIRST_CONTEXT_PROJECTION_CONFIRM_TIMEOUT_SECONDS",
        10.0,
    )
    monkeypatch.setattr(service, "_mark_first_context_bootstrap_started", _skip_bootstrap_mark)

    request = {
        "source": "api",
        "user_id": "u1",
        "message": "I love jazz and listen to it every evening.",
        "session_id": "session-durable-memory-retry",
        "client_turn_id": "turn-durable-memory-retry",
        "interaction_kind": "first_context_story",
        "first_context": {
            "question_id": "recent_feeling",
            "question_text": "最近有哪件小事，让你心情有一点变化？",
        },
    }

    try:
        first = await service.dispatch_user_message(**request)
        second = await service.dispatch_user_message(**request)
        assert first.error_code == dispatch_errors.CHAT_STORE_PERSIST_FAILED
        assert second.success is True
        assert first.message_id == second.message_id
        assert mark_attempts == 2

        for _ in range(100):
            stats = await bus.get_stats()
            if stats["queue_length"] == 0 and stats["active_dispatches"] == 0:
                break
            await asyncio.sleep(0.01)
        await subscriber.drain()

        with sqlite3.connect(runtime_paths_with_schema.l1_memory_db_path) as db:
            l1_rows = db.execute(
                """
                SELECT event_id
                FROM fact_events
                WHERE source = 'chat'
                  AND event_type = ?
                  AND idempotency_key = ?
                """,
                ("UserMessage", second.message_id),
            ).fetchall()
        assert len(l1_rows) == 1
        with sqlite3.connect(runtime_paths_with_schema.memory_db_path) as db:
            assert db.execute(
                """
                SELECT COUNT(*)
                FROM l2_projection_jobs
                WHERE event_id = ?
                """,
                (l1_rows[0][0],),
            ).fetchone() == (1,)
    finally:
        await subscriber.stop()
        await bus.stop()
        await memory.shutdown()


@pytest.mark.parametrize("targets", [None, (), (EndpointRef("phone", "telegram", "owner"),)])
async def test_explicit_delivery_targets_survive_admission_and_metadata_cannot_forge_them(monkeypatch, targets):
    queue = _FakeRuntimeCommandQueue()
    store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    outcome = await service.dispatch_user_message(
        source="api", user_id="u1", message="hello", session_id="session", delivery_targets=targets,
        validate_delivery_targets=AsyncMock(),
        metadata={"delivery_targets": [EndpointRef("forged", "telegram", "other").to_dict()]},
    )
    assert outcome.success
    metadata = queue.commands[0].metadata
    if targets is None:
        assert "delivery_targets" not in metadata
    else:
        assert metadata["delivery_targets"] == [target.to_dict() for target in targets]


async def test_retry_reuses_admission_when_endpoint_discovery_fails(monkeypatch):
    queue = _FakeRuntimeCommandQueue()
    store = _FakeChatStore()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    validate = AsyncMock()
    args = dict(source="api", user_id="u1", message="hello", session_id="session",
                client_turn_id="retry-device", delivery_targets=(EndpointRef("home", "speaker", "room"),),
                validate_delivery_targets=validate)
    first = await service.dispatch_user_message(**args)
    assert first.success
    validate.side_effect = RuntimeError("Discovery unavailable")
    second = await service.dispatch_user_message(**args)
    assert second.success
    assert second.message_id == first.message_id
    validate.assert_awaited_once()
    assert len(queue.commands) == 1
    with pytest.raises(RuntimeError, match="Discovery unavailable"):
        await service.dispatch_user_message(**{**args, "client_turn_id": "new-device-request"})


@pytest.mark.asyncio
async def test_feedback_binds_selected_bubble_and_replays_accepted_scope(monkeypatch):
    from magi.agent.task_agents.common import UserMessagePayload
    from magi.chat.task_agent.reply_context import ChatReplyContextMixin

    queue = _FakeRuntimeCommandQueue()
    store, projector = _FakeChatStore(), _FakeChatProjector()
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: projector)
    active = AsyncMock(return_value="seven")
    monkeypatch.setattr(ingress_receipts, "_resolve_active_persona_id", active)
    base = dict(
        turn_id="first", session_id="s", user_id="local_user", persona_id="seven", is_final=True,
        is_visible=True, replaced_by_message_id=None, message_kind="assistant_rhythm_segment", role="assistant",
    )
    first = SimpleNamespace(**{**base, "message_kind": "user_text", "role": "user"}, message_id="q")
    good = SimpleNamespace(**base, message_id="b1", content_text="private earlier bubble")
    target = SimpleNamespace(**base, message_id="b2", content_text="the advice")
    store.get_message = AsyncMock(return_value=target)
    store.load_completed_transcripts = AsyncMock(return_value={"first": [first, good, target]})
    args = dict(
        source="api", user_id="local_user", session_id="s", message="别急着分析", client_turn_id="fb",
        reply_to_message_id="b2", metadata={"reply_feedback_scope": "turn", "feedback_target_turn_id": "forged"},
    )
    for key, invalid in (
        ("role", "user"), ("message_kind", "assistant_interim"), ("is_final", False), ("is_visible", False),
        ("persona_id", "chichi"), ("session_id", "other"), ("user_id", "other"), ("replaced_by_message_id", "new"),
    ):
        with monkeypatch.context() as scoped:
            scoped.setattr(target, key, invalid)
            assert (await service.dispatch_user_message(**args)).error_code == "REPLY_FEEDBACK_UNAVAILABLE"
    assert not store.created_turns and not queue.commands and not projector.user_messages
    assert (await service.dispatch_user_message(**args)).success
    expected = {"reply_feedback_scope": "turn", "feedback_target_message_id": "b2", "feedback_target_turn_id": "first"}
    assert store.created_turns[0]["message_payload"] == expected
    assert projector.user_messages[0]["metadata"] == expected
    payload = UserMessagePayload.from_dict(
        {"user_id": "local_user", "session_id": "s", "turn_id": "fb", "metadata": queue.commands[0].metadata},
        fallback_user_id="local_user",
    )
    assert payload.to_dict()["reply_feedback_scope"] == "turn"
    current = SimpleNamespace(**{**base, "turn_id": "fb"}, reply_to_message_id="b2")
    store.get_latest_message_for_turn = AsyncMock(return_value=current)
    resolver = ChatReplyContextMixin()
    resolver._chat_store = store
    context = await resolver._resolve_reply_context(payload)
    assert context.content_excerpt == "the advice"
    assert context.structured_payload == {"reply_feedback_scope": "turn"}
    target.is_visible = False
    assert await resolver._resolve_reply_context(payload) is None
    active.return_value = "chichi"
    assert (await service.dispatch_user_message(**args)).success
    conflict = await service.dispatch_user_message(**{**args, "metadata": {"reply_feedback_scope": "user"}})
    assert conflict.error_code == dispatch_errors.CHAT_TURN_CONFLICT
    assert len(queue.commands) == len(store.created_turns) == 1


def test_public_send_rechecks_fixed_effort_before_persisting_but_preserves_accepted_retries(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from magi.api.routes import _build_public_router, _PUBLIC_ROUTE_METHODS
    from magi.api.routers import messages, messages_dispatch
    from magi.api.services import message_dispatch_service
    from magi.config.models import AppConfig, LLMProviderSettings, LLMSelectionSettings

    config = AppConfig()
    config.llm.providers["google"] = LLMProviderSettings(provider_type="gemini")
    core = LLMSelectionSettings(provider_id="google", model="gemini-4-neon")
    config.llm.selections["core"] = core
    options = messages_dispatch.core_reasoning_options(config, messages_dispatch.provider_registry())
    assert options is not None
    fixed = {"model_key": options.model_key, "effort": "xhigh"}
    body = {"message": "Check this", "session_id": "s1", "client_turn_id": "t1", "fixed_reasoning": fixed}
    store, queue = _FakeChatStore(), _FakeRuntimeCommandQueue()
    switch = AsyncMock(side_effect=lambda _: setattr(core, "model", "gemini-4-carbon"))
    monkeypatch.setattr(messages_dispatch, "get_config", lambda: config)
    monkeypatch.setattr(messages_dispatch, "get_runtime_system_status", AsyncMock(return_value={"runtime_ready": True}))
    monkeypatch.setattr(message_dispatch_service, "require_user_message_dispatcher", lambda: service.dispatch_user_message)
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(service, "_apply_user_prompt_submit_hook", switch)
    app = FastAPI()
    app.include_router(_build_public_router(messages.user_messages_router, _PUBLIC_ROUTE_METHODS["messages"]),
                       prefix="/api/messages")
    with TestClient(app) as client:
        url = "/api/messages/send"
        assert client.post(url, json={**body, "reasoning_preference": "fast"}).status_code == 422
        core.model = "gemini-4-unknown"
        assert client.post(url, json=body).status_code == 409
        switch.assert_not_awaited()
        core.model = "gemini-4-neon"
        assert client.post(url, json=body).status_code == 409
        switch.assert_awaited_once()
        assert not store.created_turns and not queue.commands
        core.model = "gemini-4-neon"
        switch.side_effect, switch.return_value = None, None
        accepted = client.post(url, json=body).json()
        assert accepted["success"]
        core.model = "gemini-4-carbon"
        replay = client.post(url, json=body).json()
        assert replay["success"] and replay["data"]["message_id"] == accepted["data"]["message_id"]
    assert len(store.created_turns) == len(queue.commands) == 1
    assert queue.commands[0].metadata["fixed_reasoning"] == fixed


def test_guided_answer_rechecks_context_only_for_new_turns(monkeypatch, tmp_path, _default_chat_projector):
    """A change after setup readiness must not admit text under a different recipient."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from magi.api.routes import _build_public_router, _PUBLIC_ROUTE_METHODS
    from magi.api.routers import config, messages, messages_dispatch
    from magi.api.routers.config_schemas import FullPersonalityConfigModel
    from magi.api.services import message_dispatch_service
    from magi.config import loader

    active = AsyncMock(return_value="persona-active")
    hook = AsyncMock(return_value=None)
    store = _FakeChatStore()
    queue = _FakeRuntimeCommandQueue()
    monkeypatch.setattr(loader, "get_magi_home", lambda: tmp_path)
    monkeypatch.setattr(loader, "_loader", None)
    monkeypatch.setattr(config, "_load_full_personality", FullPersonalityConfigModel)
    monkeypatch.setattr(messages_dispatch, "get_runtime_system_status", AsyncMock(return_value={"runtime_ready": True}))
    monkeypatch.setattr(message_dispatch_service, "require_user_message_dispatcher", lambda: service.dispatch_user_message)
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(service, "_apply_user_prompt_submit_hook", hook)
    monkeypatch.setattr(ingress_receipts, "_resolve_active_persona_id", active)
    monkeypatch.setattr(turn_projection, "wait_for_chat_memory_projection", AsyncMock(return_value=True))
    monkeypatch.setattr(service, "_mark_first_context_bootstrap_started", AsyncMock(return_value=None))
    app = FastAPI()
    app.include_router(_build_public_router(messages.user_messages_router, _PUBLIC_ROUTE_METHODS["messages"]),
                       prefix="/api/messages")
    guard = {"revision": config._build_onboarding_snapshot().revision, "persona_id": "persona-active"}
    body = {
        "message": "Lin", "session_id": "s-guided", "client_turn_id": "t-guided",
        "interaction_kind": "first_context_story",
        "first_context": {"question_id": "preferred_name", "question_text": "希望 Magi 平时怎么称呼你？昵称就可以。"},
        "onboarding_precondition": guard, "metadata": {"onboarding_precondition": {"revision": "fake"}},
    }
    with TestClient(app) as client:
        url = "/api/messages/send"
        assert client.post(url, json={**body, "client_turn_id": None}).status_code == 422
        assert client.post(url, json={**body, "first_context": None, "interaction_kind": None}).status_code == 422
        active.return_value = "other"
        assert client.post(url, json=body).status_code == 409
        active.return_value = "persona-active"
        old_language = config._build_onboarding_snapshot().preferences.language
        assert loader.save_config({"preferences.language": "en" if old_language == "zh" else "zh"})
        assert client.post(url, json=body).status_code == 409
        hook.assert_not_awaited()
        guard["revision"] = config._build_onboarding_snapshot().revision
        active.side_effect = ["persona-active", "other"]
        assert client.post(url, json=body).status_code == 409
        hook.assert_awaited_once()
        assert not store.created_turns and not queue.commands and not _default_chat_projector.user_messages
        active.side_effect = None
        accepted = client.post(url, json=body).json()
        assert accepted["success"]
        active.return_value = "other"
        guard["revision"] = "f" * 64
        replay = client.post(url, json=body).json()
        assert replay["success"] and replay["data"]["message_id"] == accepted["data"]["message_id"]
        assert "onboarding_precondition" not in str(store.created_turns)
        assert len(store.created_turns) == len(queue.commands) == len(_default_chat_projector.user_messages) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "changed"), [
    ("user_id", "other"), ("session_id", "other"), ("turn_id", "other"),
    ("source", "channel:other"), ("runtime_namespace", "other"), ("message", "do something else"),
    ("metadata", "damaged"), ("attachments", "damaged"),
])
async def test_retry_rejects_damaged_accepted_input_before_scheduling(
    monkeypatch, runtime_paths_with_schema, field, changed,
):
    import json

    from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore

    queue, projector = _FakeRuntimeCommandQueue(), _FakeChatProjector()
    db_path = runtime_paths_with_schema.chat_db_path
    store = ChatStore(db_path=str(db_path))
    monkeypatch.setattr(service, "require_runtime_command_queue", lambda: queue)
    monkeypatch.setattr(service, "get_chat_store", lambda: store)
    monkeypatch.setattr(ingress_delivery, "get_chat_projector", lambda: projector)
    request = dict(source="api", user_id="u1", session_id="s1", client_turn_id="t1", message="original message")
    try:
        with monkeypatch.context() as first:
            first.setattr(queue, "schedule_user_message", AsyncMock(side_effect=RuntimeError("offline")))
            result = await service.dispatch_user_message(**request)
            assert result.error_code == dispatch_errors.RUNTIME_COMMAND_QUEUE_ENQUEUE_FAILED
        delivery = await store.get_user_turn_delivery(turn_id="t1")
        assert delivery.delivery_state == "ready"
        with sqlite3.connect(db_path) as db:
            db.execute(
                "UPDATE chat_user_turn_delivery SET runtime_envelope_json = ? WHERE turn_id = ?",
                (json.dumps({**delivery.runtime_envelope, field: changed}), "t1"),
            )
        retried = await service.dispatch_user_message(**request)
        assert retried.error_code == dispatch_errors.CHAT_STORE_PERSIST_FAILED
        assert not queue.commands
        assert (await store.get_user_turn_delivery(turn_id="t1")).delivery_state == "ready"
    finally:
        await store.shutdown()

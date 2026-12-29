"""Exercise in-flight controls across the real chat handler, durable store and delivery seam."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt

from agent.test_chat_postprocess_service import (
    ChatPostProcessService, _FakeContextAssembler, _FakeEventEmitter, _chat_sse_seam,
    _create_admitted_user_turn, _plain_non_streamed_context_and_result,
    chat_store as chat_store, runtime_trace_store as runtime_trace_store,
    trace_event_bus as trace_event_bus,
)
from chat.test_required_memory_lookup import QUESTION, _guided, chat_runtime as chat_runtime
from magi.agent.task_agents.common import UserMessagePayload
from magi.agent.task_agents.handlers.contracts import PreparedAgentRunRequest
from magi.agent.task_agents.handlers.handlers import AgentRunHandler
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.chat.task_agent.memory_access import turn_memory_use
from magi.chat.task_agent.turn_admission_service import ChatTurnAdmissionService
from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from magi.control.cancel import SessionRunCancelToken
from magi.control.run_control import null_run_control
from magi.memory.use_context import bind_use


@pytest.mark.usefixtures("bound_chat_reader")
@pytest.mark.asyncio
@pytest.mark.parametrize("question", [QUESTION, "我之前看的冬季轮渡改线后，从哪坐船？"])
@pytest.mark.parametrize("moment", ["before", "during", "before_commit"])
async def test_withdrawal_releases_the_new_turn_and_never_publishes_the_old_answer(
    question, moment, monkeypatch, runtime_trace_store, chat_store, trace_event_bus, chat_runtime,
):
    owner, session = "local_user", "session-1"
    restriction = "先不要查我的记录，请只回复收到。"
    host, retrieve = chat_runtime
    plans = SimpleNamespace(current_run_plan=lambda *args, **kwargs: None)
    monkeypatch.setattr("magi.control.provider.resolve_control_session_store", lambda: plans)
    agent = ChatTaskAgent(agent_id=owner, llm_adapter=host.llm, chat_store=chat_store)
    sessions = agent._session_run_coordinator
    context, _ = _plain_non_streamed_context_and_result(turn_id="turn")
    context.latest_payload = UserMessagePayload(user_id=owner, session_id=session, turn_id="turn", content=question)
    context.latest_user_message = context.latest_fact.payload["content"] = question
    context.latest_fact.delivery_attempt_no = 0
    context.latest_fact.runtime_command_id = 101
    await _create_admitted_user_turn(chat_store, turn_id="turn", message_text=question)
    run = context.active_run = sessions.handle_user_turn(context.latest_payload, source_fact=context.latest_fact).active_run
    context.session_run_id, context.session_run_revision = run.run_id, run.revision
    ids = dict(session_id=session, run_id=run.run_id, revision=run.revision)
    control = context.control = null_run_control()
    control.cancel_token = SessionRunCancelToken(coordinator=sessions, **ids)
    consumed = AsyncMock()
    control.input_queue = sessions.create_run_input_queue(
        **ids, root=ChatInputAttempt("turn", 0, 101), user_id=owner, merge_inputs=consumed,
    )
    sessions.register_active_run_control(session, run.run_id, control)
    context.streaming_chat_enabled = False
    released = []
    deliver = AsyncMock(wraps=_chat_sse_seam(runtime_trace_store))
    post = agent._postprocess_service = ChatPostProcessService(
        agent_id="chat:local_user", context_assembler=_FakeContextAssembler(), get_event_emitter=_FakeEventEmitter,
        runtime_trace_store=runtime_trace_store,
        chat_store=chat_store, event_bus=trace_event_bus, deliver_final_response=deliver,
        complete_session_run=lambda s, r, v: sessions.complete_run_with_pending_inputs(session_id=s, run_id=r, revision=v),
        resolve_session_run_status=lambda s, r, v: sessions.get_run_status(session_id=s, run_id=r, revision=v),
        release_pending_inputs=lambda s, items: released.extend(item.turn_id for item in items),
    )

    async def steer():
        await _create_admitted_user_turn(
            chat_store, turn_id="second", message_text=restriction, command_id=102, run_disposition="message",
        )
        newer = _plain_non_streamed_context_and_result(turn_id="second")[0].latest_fact
        newer.payload.update(content=restriction, run_disposition="message")
        newer.delivery_attempt_no, newer.runtime_command_id = 0, 102
        assert await agent.add_fact(newer)

    async def lookup(*args, **kwargs):
        if moment == "during":
            await steer()
        return _guided()

    retrieve.side_effect = lookup
    host._call_llm_with_tools.return_value = {"content": "青鹭码头"}
    handler = AgentRunHandler(SimpleNamespace(
        model_context_port_factory=None, run_plan_store=plans, background_launch_service=None,
        session_run_coordinator=sessions, function_calling_orchestrator=host,
    ))
    request = PreparedAgentRunRequest(
        mode=None, context=context, admission=ChatTurnAdmissionService().resolve(context),
        capabilities=SimpleNamespace(), selected_tools=["memory_query"], system_prompt=SYSTEM_PROMPT_CACHE_BOUNDARY,
    )
    with bind_use(await turn_memory_use(context, None)):
        if moment == "before":
            await steer()
        result = await handler.execute(request)
        if moment == "before_commit":
            await steer()
        else:
            assert result.execution_outcome["status"] == "cancelled"
            assert not result.message_payload and not result.response_text
            host._call_llm_with_tools.assert_not_awaited()
        assert not (await post.handle(context, result)).emitted
    await trace_event_bus.drain()
    assert retrieve.await_count == int(moment != "before")
    consumed.assert_not_awaited()
    deliver.assert_not_awaited()
    assert released == ["second"]
    assert (await chat_store.get_turn("turn")).status == "cancelled"
    assert (await chat_store.get_turn("second")).status not in {"merged", "cancelled", "completed"}
    assert all(item.role == "user" for item in await chat_store.list_messages(session_id=session))


@pytest.mark.usefixtures("bound_chat_reader")
@pytest.mark.asyncio
@pytest.mark.parametrize("question", [QUESTION, "我之前看的冬季轮渡改线后，从哪坐船？"])
async def test_redelivery_during_recall_revokes_the_old_decision(
    question, chat_runtime, chat_store,
):
    host, retrieve = chat_runtime
    agent = ChatTaskAgent(agent_id="local_user", llm_adapter=host.llm, chat_store=chat_store)
    sessions = agent._session_run_coordinator
    post = agent._postprocess_service
    await _create_admitted_user_turn(chat_store, turn_id="turn", message_text=question)
    context, _ = _plain_non_streamed_context_and_result(turn_id="turn")
    context.latest_payload.content = context.latest_user_message = context.latest_fact.payload["content"] = question
    active = context.active_run = sessions.handle_user_turn(
        context.latest_payload, source_fact=context.latest_fact,
    ).active_run
    context.session_run_id = active.run_id
    control = context.control = null_run_control()
    ids = dict(session_id=active.session_id, run_id=active.run_id, revision=active.revision)
    control.cancel_token = SessionRunCancelToken(coordinator=sessions, **ids)
    control.input_queue = sessions.create_run_input_queue(
        **ids, root=active.root_attempt, user_id=context.user_id, merge_inputs=post.merge_run_inputs,
    )
    context.streaming_chat_enabled = False
    pending = "Please use English."

    async def rotate(*args, **kwargs):
        await _create_admitted_user_turn(chat_store, turn_id="second", message_text=pending, command_id=102)
        newer = _plain_non_streamed_context_and_result(turn_id="second")[0].latest_fact
        newer.runtime_command_id = 102
        newer.payload.update(content=pending)
        assert await agent.add_fact(newer)
        assert await chat_store.prepare_user_turn_delivery_attempt(
            turn_id="turn", expected_attempt_no=0, updated_at_ms=1710000001000,
        )
        return _guided()

    retrieve.side_effect = rotate
    host._call_llm_with_tools.return_value = {"content": "青鹭码头"}
    handler = AgentRunHandler(SimpleNamespace(
        model_context_port_factory=None, run_plan_store=SimpleNamespace(current_run_plan=lambda *args, **kwargs: None),
        background_launch_service=None, session_run_coordinator=sessions, function_calling_orchestrator=host,
    ))
    request = PreparedAgentRunRequest(
        mode=None, context=context, admission=ChatTurnAdmissionService().resolve(context),
        capabilities=SimpleNamespace(), selected_tools=["memory_query"], system_prompt=SYSTEM_PROMPT_CACHE_BOUNDARY,
    )
    with bind_use(await turn_memory_use(context, None)):
        result = await handler.execute(request)
    retrieve.assert_awaited_once()
    host._call_llm_with_tools.assert_not_awaited()
    assert result.execution_outcome["status"] == "cancelled"
    assert not result.message_payload and not result.response_text
    assert (await chat_store.get_user_turn_delivery(turn_id="turn")).delivery_state == "ready"
    assert (await chat_store.get_user_turn_delivery(turn_id="second")).delivery_state == "admitted"
    completed, remaining = sessions.complete_run_with_pending_inputs(**ids)
    assert completed and [turn.turn_id for turn in remaining] == ["second"]

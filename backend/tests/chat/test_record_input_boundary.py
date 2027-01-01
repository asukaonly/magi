"""Exercise in-flight controls across the real chat handler, durable store and delivery seam."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.chat_handler import assembled_prompt


from _shared.chat_delivery import reply_port


from agent.test_chat_postprocess_service import (
    ChatPostProcessService, _chat_sse_seam,
    _create_admitted_user_turn, _plain_non_streamed_context_and_result,
    chat_store as chat_store, runtime_trace_store as runtime_trace_store,
    trace_event_bus as trace_event_bus,
)
from chat.test_required_memory_lookup import QUESTION, _guided, chat_runtime as chat_runtime, select_memory_query
from magi.agent.task_agents.common import CapabilitySelection, UserMessagePayload
from magi.agent.task_agents.handlers.contracts import PreparedAgentRunRequest
from magi.agent.task_agents.handlers.handlers import AgentRunHandler
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.chat.task_agent.memory_access import turn_memory_use
from magi.chat.task_agent.turn_admission_service import ChatTurnAdmissionService
from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from magi.control.run_control import null_run_control
from magi.memory.use_context import bind_use


@pytest.mark.usefixtures("bound_chat_reader")
@pytest.mark.asyncio
@pytest.mark.parametrize("question", [QUESTION, "我之前看的冬季轮渡改线后，从哪坐船？"])
@pytest.mark.parametrize("moment", ["before", "during", "before_commit"])
async def test_withdrawal_releases_the_new_turn_and_never_publishes_the_old_answer(
    question, moment, runtime_trace_store, chat_store, trace_event_bus, chat_runtime,
):
    owner, session = "local_user", "session-1"
    restriction = "先不要查我的记录，请只回复收到。"
    host, retrieve = chat_runtime
    from magi.control.session_store import ControlSessionStore

    plans = ControlSessionStore()
    agent = ChatTaskAgent(agent_id=owner, llm_adapter=host.llm, chat_store=chat_store, run_plan_store=plans)
    sessions = agent._session_run_coordinator
    context, _ = _plain_non_streamed_context_and_result(turn_id="turn")
    context.latest_payload = UserMessagePayload(user_id=owner, session_id=session, turn_id="turn", content=question)
    context.latest_user_message = context.latest_fact.payload["content"] = question
    context.latest_fact.delivery_attempt_no = 0
    context.latest_fact.runtime_command_id = 101
    await _create_admitted_user_turn(chat_store, turn_id="turn", message_text=question)
    run = context.active_run = sessions.handle_user_turn(context.latest_payload, source_fact=context.latest_fact)
    control = context.control = null_run_control()
    consumed = AsyncMock()
    assert await chat_store.claim_admitted_run(claim=run.claim, updated_at_ms=1710000000003)
    control.input_queue = sessions.create_run_input_queue(run.claim, merge_inputs=consumed)
    sessions.register_active_run_control(run, control)
    context.streaming_chat_enabled = False
    released = []

    async def release(_session, items):
        released.extend(item.turn_id for item in items)

    deliver = AsyncMock(wraps=_chat_sse_seam(runtime_trace_store))
    post = agent._postprocess_service = ChatPostProcessService(
        runtime_trace_store=runtime_trace_store,
        chat_store=chat_store, event_bus=trace_event_bus, delivery=reply_port(deliver),
        session_runs=sessions, release_pending_inputs=release,
    )

    async def steer():
        await _create_admitted_user_turn(
            chat_store, turn_id="second", message_text=restriction, command_id=102,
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
    if question == QUESTION:
        host._call_llm_with_tools.return_value = {"content": "青鹭码头"}
    else:
        select_memory_query(host, question, "青鹭码头")
    handler = AgentRunHandler(SimpleNamespace(
        model_context_port_factory=None, run_plan_store=plans, notify_control_ready=AsyncMock(), background_launch_service=None,
        session_run_coordinator=sessions, function_calling_orchestrator=host,
    ))
    request = PreparedAgentRunRequest(
        prompt_context=assembled_prompt(), attachments=[],
        mode=None, context=context, admission=ChatTurnAdmissionService().resolve(context),
        capabilities=CapabilitySelection(tools=["memory_query"]), system_prompt=SYSTEM_PROMPT_CACHE_BOUNDARY,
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
            assert host._call_llm_with_tools.await_count == int(question != QUESTION and moment == "during")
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
    )
    control = context.control = null_run_control()
    assert await chat_store.claim_admitted_run(claim=active.claim, updated_at_ms=1710000000003)
    control.input_queue = sessions.create_run_input_queue(active.claim, merge_inputs=post.merge_run_inputs)
    sessions.register_active_run_control(active, control)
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
    if question == QUESTION:
        host._call_llm_with_tools.return_value = {"content": "青鹭码头"}
    else:
        select_memory_query(host, question, "青鹭码头")
    handler = AgentRunHandler(SimpleNamespace(
        model_context_port_factory=None, run_plan_store=SimpleNamespace(current_run_plan=lambda *args, **kwargs: None),
        notify_control_ready=AsyncMock(), background_launch_service=None, session_run_coordinator=sessions, function_calling_orchestrator=host,
    ))
    request = PreparedAgentRunRequest(
        prompt_context=assembled_prompt(), attachments=[],
        mode=None, context=context, admission=ChatTurnAdmissionService().resolve(context),
        capabilities=CapabilitySelection(tools=["memory_query"]), system_prompt=SYSTEM_PROMPT_CACHE_BOUNDARY,
    )
    with bind_use(await turn_memory_use(context, None)):
        result = await handler.execute(request)
    retrieve.assert_awaited_once()
    assert host._call_llm_with_tools.await_count == int(question != QUESTION)
    assert result.execution_outcome["status"] == "cancelled"
    assert not result.message_payload and not result.response_text
    assert (await chat_store.get_user_turn_delivery(turn_id="turn")).delivery_state == "ready"
    assert (await chat_store.get_user_turn_delivery(turn_id="second")).delivery_state == "admitted"
    completed, remaining = sessions.complete_run_with_pending_inputs(active)
    assert completed and [turn.turn_id for turn in remaining] == ["second"]


@pytest.mark.usefixtures("bound_chat_reader")
@pytest.mark.asyncio
@pytest.mark.parametrize("launch,condition", [
    (True, "active"), (False, "active"), (True, "retired"), (True, "failed_notification"),
])
async def test_control_availability_is_announced_at_the_handler_boundary(
    chat_store, runtime_trace_store, monkeypatch, launch, condition,
):
    import json
    from magi.agent.execution.function_calling import ExecutionOutcome
    from magi.core.client_events import ProductTurnControl

    agent = ChatTaskAgent(
        agent_id="session-1", llm_adapter=SimpleNamespace(), chat_store=chat_store,
        runtime_trace_store=runtime_trace_store, background_launch_service=SimpleNamespace() if launch else None,
    )
    context, _ = _plain_non_streamed_context_and_result()
    await _create_admitted_user_turn(chat_store, turn_id="turn-1")
    sessions = agent._session_run_coordinator
    run = context.active_run = sessions.handle_user_turn(context.latest_payload, source_fact=context.latest_fact)
    assert await chat_store.claim_admitted_run(claim=run.claim, updated_at_ms=1710000000003)
    control = context.control = null_run_control()
    sessions.register_active_run_control(run, control)
    if condition == "retired":
        sessions.complete_run_with_pending_inputs(run)
    if condition == "failed_notification":
        monkeypatch.setattr(runtime_trace_store, "append_notification", AsyncMock(side_effect=OSError("offline")))

    async def execute(*args, **kwargs):
        notices = [item for item in await runtime_trace_store.list_notifications(after_id=0)
                   if item.channel == "execution_control"]
        if condition == "active":
            assert len(notices) == 1
            hint = ProductTurnControl.model_validate(json.loads(notices[0].payload_json))
            assert (hint.user_id, hint.session_id, hint.turn_id, hint.run_id) == (
                context.user_id, context.session_id, run.root_turn_id, run.run_id,
            )
            assert (hint.state, hint.can_cancel) == ("running", True)
            current = agent.current_session_controls(context.user_id, context.session_id)
            assert current.window == ("detach_ready" if launch else "cancel_only")
        else:
            assert not notices
        return ExecutionOutcome(status="completed", content="Accepted")

    callback = AsyncMock(side_effect=execute)
    monkeypatch.setattr(agent._coordinator._agent_run_handler, "_execute_orchestrator_run", callback)
    request = PreparedAgentRunRequest(
        prompt_context=assembled_prompt(), attachments=[],
        mode=None, context=context, admission=ChatTurnAdmissionService().resolve(context),
        capabilities=CapabilitySelection(), system_prompt=SYSTEM_PROMPT_CACHE_BOUNDARY,
    )
    await agent._coordinator.execute_request(request)
    callback.assert_awaited_once()
    assert control.detach_signal is None
    if condition == "failed_notification":
        runtime_trace_store.append_notification.assert_awaited_once()

"""Coordinator delivery integration tests."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.agent.execution.initial_read import InitialRead
from magi.chat.task_agent.record_answer import render_record_answer

from magi.agent.run_triggers import build_user_message_trigger
from magi.agent.task_agents.common import (
    CapabilitySelection, ExecutionHandlerRegistry, ExecutionResult, IncomingFactKind, UserMessagePayload,
)
from magi.agent.task_agents.handlers.contracts import (
    ChatExecutionRequest, ChatRuntimeContext, PreparedAgentRunRequest, TurnAdmissionDecision,
)
from magi.agent.task_agents.handlers.run_contracts import AgentRun
from magi.channels.chat_delivery_dispatcher import ChatDeliveryDispatcher
from magi.chat.task_agent.context_assembler import ChatContextAssembler
from magi.chat.task_agent.coordinator import ChatExecutionCoordinator
from magi.chat.task_agent.fact_classifier import ChatFactClassifier
from magi.chat.task_agent.postprocess_service import ChatPostProcessService
from magi.delivery.contracts import DeliveryFanoutResult
from magi.delivery.routing import build_delivery_plan
from magi.tools.registry import ToolRegistry
from magi_plugin_sdk.delivery import DeliveryContent
from magi_plugin_sdk.endpoints import EndpointRef


@pytest.mark.asyncio
async def test_coordinator_request_execution_defers_final_delivery_to_postprocess() -> None:
    """Execution returns its result; only the postprocess entry point sends it."""
    outcome = ExecutionResult(mode=None, response_text="final answer")
    handler = SimpleNamespace(execute=AsyncMock(return_value=outcome))
    delivered = DeliveryFanoutResult()
    dispatcher = SimpleNamespace(deliver_final_response=AsyncMock(return_value=delivered))
    coordinator = ChatExecutionCoordinator(
        tool_registry=ToolRegistry(),
        fact_classifier=ChatFactClassifier(),
        handler_registry=ExecutionHandlerRegistry(),
        agent_run_handler=handler,
        delivery_dispatcher=dispatcher,
    )
    context = _owner_turn()
    request = PreparedAgentRunRequest(
        mode=None, context=context, admission=TurnAdmissionDecision(run_kind="chat", execution_mode=None),
        capabilities=CapabilitySelection(),
    )

    assert await coordinator.execute_request(request) is outcome
    handler.execute.assert_awaited_once_with(request)
    dispatcher.deliver_final_response.assert_not_awaited()

    content = DeliveryContent(text=outcome.response_text, turn_id="turn-1", message_id="message-1")
    assert await coordinator.deliver_final_chat_response(context, content=content) is delivered
    dispatcher.deliver_final_response.assert_awaited_once_with(
        session_id=context.session_id, user_id=context.user_id,
        session_run_id=context.session_run_id, session_run_revision=context.session_run_revision,
        content=content, exclude_chat_sse=False,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("streamed", "excluded", "skip_native"),
    [(True, (), True), (False, ("chat_sse",), True), (False, ("telegram",), False)],
)
async def test_native_notifications_keep_one_committed_message(streamed, excluded, skip_native) -> None:
    router = SimpleNamespace(fanout_deliver=AsyncMock(return_value=DeliveryFanoutResult()))
    dispatcher = ChatDeliveryDispatcher(delivery_router=router)
    context = _owner_turn()
    content = DeliveryContent(
        text="‖answer‖", attachments=({"id": "a1"},), message_id="m1", turn_id="turn-1",
    )
    await _coordinator(dispatcher).deliver_final_chat_response(
        context, content=content, exclude_chat_sse=streamed, exclude_channel_types=excluded,
    )
    router.fanout_deliver.assert_awaited_once()
    call = router.fanout_deliver.await_args.kwargs
    assert [target.channel_type for target in call["targets"]] == ([] if skip_native else ["chat_sse"])
    assert call["content"] == DeliveryContent(
        text="answer", attachments=content.attachments, message_id="m1", turn_id="turn-1",
    )


@pytest.mark.asyncio
async def test_unprepared_run_cannot_consume_chat_messages() -> None:
    handler = SimpleNamespace(execute=AsyncMock())
    log = SimpleNamespace(list_visible_message_ids=AsyncMock())
    coordinator = ChatExecutionCoordinator(
        tool_registry=ToolRegistry(), fact_classifier=ChatFactClassifier(),
        handler_registry=ExecutionHandlerRegistry(), agent_run_handler=handler, conversation_log=log,
    )
    context = _owner_turn()
    context.session_run_id = "pending"
    request = ChatExecutionRequest(
        mode=None, context=context, admission=TurnAdmissionDecision(run_kind="chat", execution_mode=None),
        capabilities=CapabilitySelection(),
    )
    with pytest.raises(TypeError, match="prepared request"):
        await coordinator.execute_request(request)
    log.list_visible_message_ids.assert_not_awaited()
    handler.execute.assert_not_awaited()


def _owner_turn(
    text: str = "Where did I park yesterday?", targets: tuple[EndpointRef, ...] | None = None,
) -> ChatRuntimeContext:
    payload = UserMessagePayload(
        user_id="owner", session_id="s", turn_id="t", content=text, source="api", delivery_targets=targets,
    )
    trigger = build_user_message_trigger(
        source=payload.source, requester="owner", content=text, turn_id="t", delivery_targets=targets,
    )
    return ChatRuntimeContext(
        agent_id="owner", agent_type="chat", runtime_key="chat:owner", user_id="owner", session_id="s",
        history_key="owner::s", history=[], conversation_history=[], recent_facts=[], batch_facts=[],
        latest_fact=None, latest_payload=payload, latest_user_message=text,
        incoming_fact_kind=IncomingFactKind.USER_MESSAGE, active_run=AgentRun("s", "run", trigger=trigger),
    )


def _coordinator(dispatcher: ChatDeliveryDispatcher) -> ChatExecutionCoordinator:
    return ChatExecutionCoordinator(
        tool_registry=ToolRegistry(), fact_classifier=ChatFactClassifier(),
        handler_registry=ExecutionHandlerRegistry(), agent_run_handler=SimpleNamespace(),
        delivery_dispatcher=dispatcher,
    )


_EXTERNAL = EndpointRef("work", "channel", "group")


@pytest.mark.asyncio
@pytest.mark.parametrize("unavailable", [False, True])
async def test_inherited_or_unresolved_destinations_disable_only_host_fact_check(unavailable: bool) -> None:
    prefs = AsyncMock(return_value={"delivery_targets": [_EXTERNAL.to_dict()]})
    if unavailable:
        prefs.side_effect = ValueError("Invalid delivery preferences")
    dispatcher = ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=prefs)
    context = _owner_turn()
    decision = await _coordinator(dispatcher).admit_context(context)
    assert not decision.requires_memory_evidence and decision.allow_memory_lookup
    assert context.owner_recall_delivery_plan is None
    prefs.assert_awaited_once_with("owner")


@pytest.mark.asyncio
@pytest.mark.parametrize("force_native", [False, True])
@pytest.mark.parametrize("text", ["Where did I park yesterday?", "Please check my records for my train seat."])
async def test_host_fact_check_pins_native_plan_until_response_persistence(force_native: bool, text: str) -> None:
    external = {"delivery_targets": [_EXTERNAL.to_dict()]}
    prefs = AsyncMock(return_value=external if force_native else {})
    dispatcher = ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=prefs)
    context = _owner_turn(text, targets=() if force_native else None)
    assert (await _coordinator(dispatcher).admit_context(context)).requires_memory_evidence
    prefs.return_value = external
    service = ChatPostProcessService(
        agent_id="owner", context_assembler=ChatContextAssembler(), get_event_emitter=lambda: None,
        get_task_agent_manager=lambda: None, get_source_hub=lambda: None,
        plan_delivery=dispatcher.resolve_delivery_plan,
    )
    prepared = SimpleNamespace(turn_id="t")
    await service._prepare_chat_delivery_state(context, prepared)
    assert prepared.delivery_plan == build_delivery_plan(session_id="s", user_id="owner")
    prefs.assert_awaited_once_with("owner")


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "How do I make tea?", "不要查我的记录，我上次去了哪？",
])
async def test_other_turns_do_not_resolve_destinations_early(text: str) -> None:
    prefs = AsyncMock()
    dispatcher = ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=prefs)
    context = _owner_turn(text)
    assert not (await _coordinator(dispatcher).admit_context(context)).requires_memory_evidence
    prefs.assert_not_awaited()


@pytest.mark.parametrize("delivery", ["native", "external", "unresolved", "override", "missing", "timeout", "empty"])
async def test_chat_reference_pins_only_verified_native_destinations(monkeypatch, delivery):
    from magi.agent.task_agents.handlers.handlers import AgentRunHandler
    from magi.context import ContextAssemblyService, PromptContextAssembler, PromptContextRenderer
    from magi.context.retrieval import ContextRetrievalService
    from magi.memory.chat_association import ChatAssociation
    from magi.utils.model_context_messages import set_runtime_message_provenance

    external = {"delivery_targets": [_EXTERNAL.to_dict()]}
    prefs = AsyncMock(return_value=external if delivery in {"external", "override"} else {})
    if delivery == "unresolved":
        prefs.side_effect = ValueError("Invalid delivery preferences")
    dispatcher = ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=prefs)
    coordinator = _coordinator(None if delivery == "missing" else dispatcher)
    context = _owner_turn("刚在北门遇到修相机的朋友。", targets=() if delivery == "override" else None)
    for turn in ("old", "a", "b", "c", "d"):
        message = {"role": "user", "content": "Earlier conversation"}
        set_runtime_message_provenance(message, origin_turn_id=turn)
        context.history.append(message)
    decision = await coordinator.admit_context(context)
    prefs.assert_not_awaited()
    quote = "在老街修好了那台双反。"
    validate = AsyncMock()
    reader = AsyncMock(return_value=None if delivery == "empty" else ChatAssociation((quote,), validate))
    if delivery == "timeout":
        reader.side_effect = TimeoutError("Local lookup unavailable")
    monkeypatch.setattr("magi.context.retrieval.related_user_quotes", reader)
    memory = SimpleNamespace()
    service = ContextAssemblyService(
        agent_id="owner", agent_type="chat", prompt_context_assembler=PromptContextAssembler(),
        prompt_context_renderer=PromptContextRenderer(),
        retrieval_memory_provider=ContextRetrievalService(memory).build_retrieved_memory_payload,
    )
    handler = AgentRunHandler(SimpleNamespace(
        context_service=service, coordinator=coordinator, run_plan_store=SimpleNamespace(), model_context_port_factory=None,
    ))
    package = await handler._build_prompt_package(SimpleNamespace(context=context, admission=decision), ["memory_query"])
    reader.assert_awaited_once_with(
        memory, user_id="owner", excluded_turn_ids=frozenset({"t", "a", "b", "c", "d"}),
        query=context.latest_user_message, persona_id=None, verify_exchange=None, verify_original=None,
    )
    context.session_run_id = "test-run"
    request = PreparedAgentRunRequest(
        mode=None, context=context, admission=decision, capabilities=CapabilitySelection(),
        prompt_context=package.prompt_context, system_prompt=package.system_prompt, working_context=package.working_context,
    )
    run = handler._build_agent_run_request(request, execution_workspace=None, turn_id="t", control=None)
    validate.assert_not_awaited()
    assert quote not in package.system_prompt and quote not in package.runtime_world_state
    if delivery in {"native", "override"}:
        assert run.before_dispatch is not None
        await run.before_dispatch()
        validate.assert_awaited_once_with()
        assert package.working_context.count(quote) == 1
        assert "Any connection is tentative" in package.working_context
        prefs.return_value = external
        service = ChatPostProcessService(
            agent_id="owner", context_assembler=ChatContextAssembler(), get_event_emitter=lambda: None,
            get_task_agent_manager=lambda: None, get_source_hub=lambda: None,
            plan_delivery=dispatcher.resolve_delivery_plan,
        )
        prepared = SimpleNamespace(turn_id="t")
        await service._prepare_chat_delivery_state(context, prepared)
        assert prepared.delivery_plan == build_delivery_plan(session_id="s", user_id="owner")
        prefs.assert_awaited_once_with("owner")
    else:
        assert run.before_dispatch is None
        assert context.owner_recall_delivery_plan is None
        assert quote not in package.working_context
        if delivery in {"timeout", "empty"}:
            prefs.assert_not_awaited()
            assert package.memory_retrieval_status == "empty"


@pytest.mark.parametrize("condition", [
    "decline", "verify", "required", "feedback", "reply", "skill", "delivery", "task", "replay", "channel",
])
async def test_ineligible_messages_cannot_request_chat_associations(condition):
    from magi.agent.task_agents.handlers.handlers import AgentRunHandler

    context = _owner_turn("今天又碰到小陈了。")
    coordinator = _coordinator(None)
    decision = await coordinator.admit_context(context)
    if condition == "decline":
        decision.allow_memory_lookup = False
    elif condition == "verify":
        decision.initial_read = InitialRead(context.latest_user_message)
    elif condition == "required":
        decision.initial_read = InitialRead(context.latest_user_message, render_record_answer)
    elif condition == "feedback":
        context.recall_feedback = SimpleNamespace()
    elif condition == "reply":
        context.latest_payload.reply_to_message_id = "reply"
    elif condition == "skill":
        context.latest_payload.skill_invocation = {"name": "tool"}
    elif condition == "delivery":
        context.latest_payload.delivery_targets = (_EXTERNAL,)
    elif condition == "task":
        context.latest_payload.personal_task_id = "task"
    elif condition == "replay":
        context.current_turn_in_model_context = True
    elif condition == "channel":
        context.latest_payload.source = "channel"
    service = SimpleNamespace(build_prompt_package=AsyncMock())
    handler = AgentRunHandler(SimpleNamespace(context_service=service, coordinator=coordinator))
    await handler._build_prompt_package(SimpleNamespace(context=context, admission=decision), ["memory_query"])
    assert service.build_prompt_package.await_args.kwargs["chat_association"] is None


@pytest.mark.asyncio
async def test_scope_precedes_retrieval_and_binds_private_reply_to_single_plan():
    from magi.memory.use_context import bind_use
    prefs = AsyncMock(side_effect=[{}, {"delivery_targets":[_EXTERNAL.to_dict()]}])
    dispatcher = ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=prefs)
    context = _owner_turn()
    owner = _coordinator(dispatcher)
    use = await owner.memory_use(context)
    with bind_use(use):
        assert use.permits_private("owner") and not use.explicit_lookup
        assert (await owner.admit_context(context)).requires_memory_evidence
        assert await owner.pin_owner_delivery(context)
        assert context.owner_recall_delivery_plan == build_delivery_plan(session_id="s", user_id="owner")
    prefs.assert_awaited_once()


@pytest.mark.asyncio
async def test_own_reply_check_does_not_open_external_records():
    from magi.memory.use_context import bind_use, model_lookup

    dispatcher = ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=AsyncMock(return_value={}))
    context = _owner_turn("我当场卡了好一会儿，你当时怎么回复我的？")
    owner = _coordinator(dispatcher)
    use = await owner.memory_use(context)
    with bind_use(use):
        assert not use.explicit_lookup
        assert (await owner.admit_context(context)).requires_memory_evidence
        async with model_lookup("owner") as check:
            assert check.purpose == "chat" and not check.allows_external


@pytest.mark.asyncio
async def test_additional_unverified_destination_blocks_even_an_explicit_query():
    from magi.memory.use_context import bind_use
    prefs = AsyncMock(return_value={"delivery_targets": [_EXTERNAL.to_dict()]})
    owner = _coordinator(ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=prefs))
    context = _owner_turn("查一下我的记录，昨晚去哪了")
    with bind_use(await owner.memory_use(context)) as use:
        assert not use.permits_private("owner")
        decision = await owner.admit_context(context)
        assert not decision.requires_memory_evidence and not decision.allow_memory_lookup
        assert context.owner_recall_delivery_plan is None


@pytest.mark.asyncio
async def test_additional_recipient_is_reverified_before_inference(monkeypatch):
    from magi.channels.private_access import owner_reference
    from magi.config import get_config
    from magi_plugin_sdk.channels import ChannelSessionMapping
    config = get_config().model_copy(deep=True)
    monkeypatch.setattr("magi.channels.private_access.get_config", lambda: config)
    monkeypatch.setattr("magi.memory.use_context.get_config", lambda: config)
    mapping = ChannelSessionMapping("personal:tg", "dm", "s2", "local_user", metadata_json='{"external_user_id":"me"}')
    config.agent.memory.owner_channel_refs = [owner_reference(mapping)]
    prefs = AsyncMock(return_value={"delivery_targets": [EndpointRef("personal", "tg", "dm").to_dict()]})
    mapper = SimpleNamespace(lookup=AsyncMock(return_value=mapping))
    owner = _coordinator(ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=prefs, session_mapper=mapper))
    context = _owner_turn("hello")
    context.user_id = context.latest_payload.user_id = "local_user"
    context.active_run.trigger = build_user_message_trigger(source="api",requester="local_user",content="hello",turn_id="t")
    use = await owner.memory_use(context)
    assert use.permits_private("local_user") and not use.explicit_lookup
    assert not await owner.pin_owner_delivery(context)
    await use.recheck()
    mapper.lookup.return_value = None
    with pytest.raises(RuntimeError, match="authorization"):
        await use.recheck()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["audience", "session", "speaker", "source", "persona", "turn", "targets"])
async def test_protected_derivation_rechecks_original_authority(change):
    dispatcher = ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=AsyncMock(return_value={}))
    context = _owner_turn()
    guard = (await _coordinator(dispatcher).memory_use(context)).recheck
    await guard()
    if change == "audience":
        context.owner_recall_delivery_plan = build_delivery_plan(session_id="another", user_id="owner")
    elif change == "session":
        context.session_id = "another"
    elif change == "speaker":
        context.latest_payload.user_id = "guest"
    elif change == "source":
        context.latest_payload.source = "channel"
    elif change == "turn":
        context.latest_payload.turn_id = "replacement"
    elif change == "targets":
        context.latest_payload.delivery_targets = (_EXTERNAL,)
    else:
        context.active_persona_id = "another"
    with pytest.raises(RuntimeError, match="authorization"):
        await guard()


@pytest.mark.asyncio
async def test_handoff_binds_the_original_private_sender_even_between_two_approved_accounts(monkeypatch):
    from dataclasses import replace

    from magi.agent.background.contracts import BackgroundTaskSpec
    from magi.agent.background.launch import build_spec_from_request
    from magi.agent.execution.checkpoint import AgentRunCheckpoint
    from magi.agent.execution.reasoning import ReasoningPolicy, ReasoningState
    from magi.channels.private_access import owner_reference
    from magi.config import get_config
    from magi_plugin_sdk.channels import ChannelSessionMapping
    from magi_plugin_sdk.endpoints import IngressContext

    config = get_config().model_copy(deep=True)
    monkeypatch.setattr("magi.channels.private_access.get_config", lambda: config)
    monkeypatch.setattr("magi.memory.use_context.get_config", lambda: config)
    mapping = ChannelSessionMapping("personal:tg", "dm", "s", "local_user", metadata_json='{"external_user_id":"first"}')
    other = replace(mapping, metadata_json='{"external_user_id":"second"}')
    config.agent.memory.owner_channel_refs = [owner_reference(mapping), owner_reference(other)]
    mapper = SimpleNamespace(lookup=AsyncMock(return_value=mapping))
    coordinator = _coordinator(ChatDeliveryDispatcher(
        delivery_router=SimpleNamespace(), user_prefs_provider=AsyncMock(return_value={}), session_mapper=mapper,
    ))
    context = _owner_turn("hello")
    origin = EndpointRef("personal", "tg", "dm")
    ingress = IngressContext("message", "event", origin, origin)
    context.user_id = context.latest_payload.user_id = "local_user"
    context.latest_payload.source = origin.registry_key
    context.latest_payload.ingress = ingress
    trigger = build_user_message_trigger(
        source=origin.registry_key, requester="local_user", content="hello", turn_id="t", ingress=ingress,
    )
    context.active_run.trigger = trigger
    context.active_run.root_turn_id = "t"
    context.session_run_id = "run"
    use = await coordinator.memory_use(context)
    assert use.permits_private("local_user")
    policy = ReasoningPolicy()
    spec = build_spec_from_request(
        SimpleNamespace(
            context=context, capabilities=SimpleNamespace(tools=[]),
            prompt_context=SimpleNamespace(self_memory=SimpleNamespace(before_dispatch=use.recheck)),
        ),
        trigger=trigger,
        checkpoint=AgentRunCheckpoint(
            run_id="run", user_id="local_user", session_id="s", turn_id="t",
            requires_authorization=True, allow_memory_lookup=True,
            messages=[{"role": "user", "content": "hello"}], effective_system_prompt="system",
            iteration=1, reasoning_policy=policy, reasoning_state=ReasoningState.start(policy),
        ),
    )
    await spec.verify_access()
    restored = BackgroundTaskSpec.from_dict(spec.to_dict())
    assert restored.origin_owner_ref == owner_reference(mapping)
    with pytest.raises(PermissionError):
        await restored.verify_access()
    mapper.lookup.return_value = other
    with pytest.raises(RuntimeError, match="authorization"):
        await spec.verify_access()

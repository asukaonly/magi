"""Admit explicit record reads and execute them through the governed chat tool path."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.chat_handler import assembled_prompt, chat_dependencies
from magi.agent.task_agents.common import CapabilitySelection
from magi.agent.task_agents.handlers.contracts import ChatExecutionRequest, ChatRuntimeContext
from magi.personality.turn_planner import PersonaTurnPlan


from _shared.run_inputs import scripted_control

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.task_agents.handlers.run_contracts import AgentRun
from magi.agent.execution.capability_resolver import CapabilityResolver
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCallResult
from magi.agent.task_agents.common import IncomingFactKind, UserMessagePayload
from magi.agent.task_agents.handlers.contracts import PreparedAgentRunRequest
from magi.agent.task_agents.handlers.handlers import AgentRunHandler
from magi.chat.task_agent.turn_admission_service import ChatTurnAdmissionService
from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from magi.control.cancel import EventCancelToken
from magi.control.run_control import null_run_control
from magi.core.tool_capabilities import ToolCapabilities
from magi.i18n import language_context
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.tools.registry import ToolRegistry
from magi_plugin_sdk.deadline import Deadline, current_deadline

CAMERA = "请查我的记录，我的相机放在哪里？"
QUESTION = "帮我查一下以前的记录，南栖岛冬季改线后从哪里坐船？"
PRIVATE = "请查一下我的记录，雪岭山谷的储物柜在哪里？"
SONG = "请查一下我的记忆，9 月 2 日听了哪首歌，谁唱的？"


def admit(text, **kwargs):
    turn = UserMessagePayload(user_id="owner", session_id="s", turn_id="turn", content=text, **kwargs)
    context = ChatRuntimeContext(
        agent_id="owner", agent_type="chat", latest_fact=None, recent_facts=[], batch_facts=[], conversation_history=[],
        incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
        latest_payload=turn, latest_user_message=text, session_id="s", user_id="owner",
        active_run=AgentRun("s", "run", revision=1), runtime_key="chat:s", history=[],
    )
    decision = ChatTurnAdmissionService().resolve(context)
    assert decision.execution_mode is None
    return context, decision


@pytest.mark.parametrize(("text", "query"), [
    (QUESTION, "南栖岛冬季改线后从哪里坐船？"),
    (SONG, "9 月 2 日听了哪首歌，谁唱的？"),
    ("请查一下我记录里的南栖岛冬季轮渡信息", "南栖岛冬季轮渡信息"),
    ("帮我回忆我上次看了什么电影", "我上次看了什么电影"),
    ("请查一下我的记忆", ""),
    ("Search my records for the winter ferry", "the winter ferry"),
    ("Please check my memory: where did I put my camera?", "where did I put my camera?"),
    ("Could you look through my old notes for my last trip?", "my last trip?"),
])
def test_preserve_user_question(text, query):
    assert admit(text)[1].initial_read.query == query


@pytest.mark.parametrize("text", [
    "查历史记录，三国是哪一年？", "查询以前的记录", "请查一下我的记忆，把陶笛删除",
    "帮我查一下 Rust lifetime 怎么写", "你记得我吗？", "把你刚才那段话改短点",
    "他说：帮我查一下我的记忆，陶笛", "请不要查我的记录", "请查我的记录，然后帮我写一段话",
    "查一下我的记录这句话怎么翻译？", "我在学怎么用「查我的记录」", "在网上查一下我的订单",
    "查我的记录，只查工作账号里的相片", "参考我以前的记录，帮我翻译成英文",
    "查查我的记忆力怎么样？", "查一下我的记录功能怎么用", "Check my memory usage",
    "What does 'check my memory' mean?", "Check my records and write an email",
    "Don't look through my records", "Search the web for my ferry", "Search my files for notes",
])
def test_ordinary_negated_quoted_and_mixed_requests_do_not_prequery(text):
    read = admit(text)[1].initial_read
    assert read is None or read.respond is None


@pytest.mark.parametrize("extras", [
    {"source": "group"}, {"attachments": [{"id": "asset"}]}, {"recall_feedback": object()},
    {"reply_to_message_id": "original"}, {"skill_invocation": {"name": "quoted"}},
])
def test_non_owner_and_feedback_requests_do_not_read_new_evidence(extras):
    assert not admit(QUESTION, **extras)[1].initial_read


def recall(statement="冬季最后一班船从青鹭码头出发。", **updates):
    return {"recall": {
        "findings": [{"statement": statement, "occurred_at": 1796817600, "source": "notes",
                      "source_layer": "L1", "feedback_ref": "event:note-1"}],
        "answerability": "sufficient", "insufficient_evidence": False, "status": "found",
        "coverage": {"can_claim_total": False}, **updates,
    }}


@pytest.fixture
def chat_runtime(monkeypatch):
    caps = ToolCapabilities(
        memory_query=SimpleNamespace(build_query=SimpleNamespace),
        personal_retrieval=SimpleNamespace(retrieve=AsyncMock(return_value=recall())),
    )
    registry = ToolRegistry()
    registry.register(MemoryQueryTool)
    monkeypatch.setattr(
        "magi.agent.execution.function_calling._registered_tool_execution.build_tool_capabilities", lambda: caps,
    )
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: None)
    gateway = AllowAllPermissionGateway()
    gateway.gate = AsyncMock(wraps=gateway.gate)
    host = FunctionCallingOrchestrator(
        tool_registry=registry, permission_gateway=gateway,
        llm_adapter=SimpleNamespace(model_name="fake", provider_name="fake"),
    )
    host._call_llm_with_tools = AsyncMock(return_value={"content": "<tool_call>memory_query</tool_call>"})
    with language_context("zh-CN"):
        yield host, caps.personal_retrieval.retrieve


@pytest.fixture
def runtime(chat_runtime):
    yield chat_runtime
    chat_runtime[0]._call_llm_with_tools.assert_not_awaited()


async def run(runtime, text=QUESTION, *, tools=True, token=None, control=None, supports_calls=True, **layers):
    host, _ = runtime
    ctx, admission = admit(text)
    if not supports_calls:
        admission.capability_resolution = CapabilityResolver(host.tool_registry).resolve(model_supports_tool_calls=False)
    prepared = PreparedAgentRunRequest(
        attachments=[], prompt_context=assembled_prompt(persona_turn_plan=layers.pop("persona_plan", None)),
        mode=None, context=ctx, admission=admission, capabilities=CapabilitySelection(tools=["memory_query"] if tools else []),
        system_prompt=SYSTEM_PROMPT_CACHE_BOUNDARY,
        **layers,
    )
    ctrl = control or null_run_control()
    if token:
        ctrl.cancel_token = token
    plans = SimpleNamespace(current_run_plan=lambda session, run_id: None)
    handler = AgentRunHandler(chat_dependencies(model_context_port_factory=None, run_plan_store=plans))
    request = handler._build_agent_run_request(prepared, execution_workspace=None, turn_id="turn", control=ctrl)
    return await host.run(request)


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "detail"), [(QUESTION, "青鹭码头"), (SONG, "橘洲《芦苇与白雁》")])
async def test_actual_tool_runs_once_before_any_model_reply(runtime, question, detail):
    host, retrieve = runtime
    retrieve.return_value = recall(detail)
    result = await run(runtime, question, runtime_world_state="Clock", working_context="Task instructions")
    assert result.succeeded and detail in result.content
    assert "memory_query" not in result.content
    host.permission_gateway.gate.assert_awaited_once()
    retrieve.assert_awaited_once()
    req = retrieve.await_args.args[0]
    assert req.user_id == "owner" and req.session_id is None
    assert req.conversation_context is None
    assert req.exclude_user_text == question and req.query == admit(question)[1].initial_read.query
    assert retrieve.await_args.kwargs["retrieval_policy"] == "memory_only"
    assert result.message_payload["recalled_memories"][0]["record_ref"] == {"kind": "event", "id": "note-1"}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [
    "verified", "another_persona", "no_reply", "neighbor", "two_replies", "wrong_role",
    "partial", "corrected", "different_reference", "tool_text", "nonchat", "hidden",
])
async def test_reply_lookup_can_only_quote_and_cite_the_speakers_paired_original(runtime, case):
    _, retrieve = runtime
    anchor = dict(kind="event", statement="面试时我卡住了。", author_type="user",
                  source="chat", source_layer="L1", status="active",
                  feedback_ref="event:a", memory_ref="a")
    answer = dict(kind="event", statement="慢慢说，我听着。", author_type="assistant",
                  source="chat", source_layer="L1", status="active", feedback_ref="event:b", memory_ref="b",
                  chat_relation="same_turn_reply", evidence_semantics="historical_record",
                  attribution=dict(role="assistant", basis="assistant_reply", participation="current_persona"))
    anchor["conversation_context"] = [answer]
    if case == "another_persona":
        answer["attribution"]["participation"] = "archive_only"
    elif case == "no_reply":
        anchor["conversation_context"] = []
    elif case == "neighbor":
        answer["chat_relation"] = "continues"
    elif case == "two_replies":
        anchor["conversation_context"].append({**answer, "memory_ref": "c", "feedback_ref": "event:c"})
    elif case == "wrong_role":
        answer["author_type"] = "user"
    elif case == "corrected":
        anchor["correction_status"] = "later_corrected"
    elif case == "different_reference":
        answer["feedback_ref"] = "event:a"
    elif case == "tool_text":
        answer["statement"] = "<tool_call>memory_query</tool_call>"
    elif case == "nonchat":
        answer["source"] = "history_import"
    elif case == "hidden":
        answer["status"] = "hidden"

    retrieve.return_value = recall(findings=[anchor], insufficient_evidence=case == "partial")
    result = await run(runtime, "查一下我的记录，我面试时卡住那次，你当时怎么回我的？")
    assert result.succeeded
    assert "面试时我卡住了" not in result.content and "memory_query" not in result.content
    if case in ("verified", "tool_text"):
        citation, = result.message_payload["recalled_memories"]
        assert citation["record_ref"] == {"kind": "event", "id": "b"}
        assert citation["evidence_event_ids"] == ["b"]
        assert ("慢慢说，我听着" in result.content) == (case == "verified")
    else:
        assert "慢慢说" not in result.content and not result.message_payload.get("recalled_memories")


def _guided(strategy="answer", support="direct", limitation=""):
    return recall(
        findings=[
            {"memory_ref": "other", "statement": "其他路线从旧码头出发。", "feedback_ref": "event:other"},
            {"memory_ref": "note-2", "statement": "冬季改线后从青鹭码头出发。", "feedback_ref": "event:note-2"},
        ],
        answerability="sufficient" if strategy == "answer" else "partial",
        insufficient_evidence=strategy != "answer",
        answering_hints={"fact_guidance": {
            "strategy": strategy,
            "facts": [{"memory_ref": "note-2", "quote": "青鹭码头", "support": support, "limitation": limitation}],
            "missing": [limitation] if limitation else [],
        }},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("strategy", "support", "limit", "expected"), [
    ("answer", "direct", "", "青鹭码头"),
    ("qualify", "conditional", "identity_uncertain", "就是你问的人或事"),
    ("qualify", "contextual", "outcome_unconfirmed", "是否真的发生"),
    ("qualify", "contextual", "historical_only", "当时的情况"),
    ("qualify", "direct", "other_requested_detail", "还有细节不能确认"),
    ("clarify", "conditional", "identity_uncertain", "日期或相关的人名"),
    ("clarify", "conditional", "conflicting_records", "哪位当事人"),
    ("abstain", "contextual", "no_reliable_evidence", "还没法确认"),
])
async def test_explicit_lookup_binds_reply_and_citation_to_verified_record(runtime, strategy, support, limit, expected):
    runtime[1].return_value = _guided(strategy, support, limit)
    result = await run(runtime)
    assert expected in result.content and "旧码头" not in result.content
    assert all(key not in result.content for key in (strategy, support, "note-2", "memory_ref"))
    if strategy in {"answer", "qualify"}:
        assert "青鹭码头" in result.content
        citation, = result.message_payload["recalled_memories"]
        assert citation["record_ref"] == {"kind": "event", "id": "note-2"}
    else:
        assert "青鹭码头" not in result.content and not result.message_payload.get("recalled_memories")
        assert result.content.count("？") == int(strategy == "clarify")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"memory_ref": "different"}, {"statement": "unrelated"},
                                    {"correction_status": "later_corrected"}, {"truncated": True}])
async def test_explicit_lookup_cannot_quote_or_attach_an_unverified_match(runtime, change):
    data = _guided()
    data["recall"]["findings"][1].update(change)
    runtime[1].return_value = data
    with language_context("en"):
        result = await run(runtime, "Search my records for the winter ferry")
    assert "couldn’t confirm" in result.content
    assert "码头" not in result.content and not result.message_payload.get("recalled_memories")


@pytest.mark.asyncio
async def test_model_without_function_calling_still_checks_the_governed_tool(runtime):
    result = await run(runtime, tools=False, supports_calls=False)
    assert "青鹭码头" in result.content
    runtime[1].assert_awaited_once()


@pytest.mark.asyncio
async def test_no_capability_or_ambiguous_command_goes_to_clarification(runtime):
    assert "无法使用" in (await run(runtime, tools=False)).content
    assert "哪件事" in (await run(runtime, "查我的记忆")).content
    runtime[1].assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("updates", "message"), [
    ({"findings": [], "status": "not_found", "insufficient_evidence": True}, "没找到足够"),
    ({"status": "conflicted"}, "多条"),
    ({"answerability": "partial", "insufficient_evidence": True}, "不能确认"),
    ({"fact_limit": "unconfirmed_fact_subject"}, "没找到足够"),
    ({"coverage": {"reason": "memory_changed"}}, "结果已作废"),
    ({"coverage": {"archive_coverage": {"status": "failed", "next_cursor": "secret-cursor"}},
      "answerability": "partial", "insufficient_evidence": True}, "找记忆"),
    ({"coverage": {"can_claim_total": True, "total_count": 9}}, "9 条"),
    ({"coverage": {"archive_coverage": {"status": "skipped"}}, "findings": []}, "找记忆"),
])
async def test_unverified_claims_not_used_as_answers(runtime, updates, message):
    runtime[1].return_value = recall(**updates)
    result = await run(runtime)
    assert message in result.content and "青鹭" not in result.content
    assert "secret-cursor" not in str(result.to_dict())
    runtime[1].assert_awaited_once()


@pytest.mark.asyncio
async def test_runtime_error_stops_without_exposing_error_or_guessing(runtime):
    runtime[1].side_effect = RuntimeError("private://marker")
    result = await run(runtime)
    assert "失败" in result.content and "private" not in str(result.to_dict())
    assert not result.message_payload
    runtime[1].assert_awaited_once()


@pytest.mark.asyncio
async def test_ambiguous_identity_stops_before_an_action_with_a_clear_question(runtime):
    runtime[1].return_value = recall(findings=[], coverage={"reason": "ambiguous_person_reference"})
    result = await run(runtime)
    assert result.status == "blocked" and result.failure_reason == "lookup_ambiguous_person"
    assert "哪位" in result.content and not result.message_payload


@pytest.mark.asyncio
async def test_lookup_never_replays_an_entire_retrieval_after_local_recovery(runtime):
    runtime[1].side_effect = [
        recall(findings=[], coverage={"reason": "local_retrieval_timeout"}), recall(),
    ]
    result = await run(runtime)
    assert "超时" in result.content
    runtime[1].assert_awaited_once()
    assert result.status == "blocked" and result.failure_reason == "lookup_timeout"
    assert result.delivery_status == "none"
    assert runtime[1].await_args.kwargs["retrieval_policy"] == "memory_only"


@pytest.mark.asyncio
async def test_backend_timeout_is_a_bounded_transient_failure(runtime):
    runtime[1].side_effect = TimeoutError("source://sensitive-path")
    result = await run(runtime)
    assert "超时" in result.content and "sensitive-path" not in str(result.to_dict())
    runtime[1].assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [QUESTION, QUESTION + "整理成两列表格。"])
@pytest.mark.parametrize("parent_seconds", [None, 12.0])
async def test_lookup_shares_one_read_deadline_from_permission_to_retrieval(
    chat_runtime, monkeypatch, query, parent_seconds,
):
    host, retrieve = chat_runtime
    host._call_llm_with_tools.return_value = {"content": "青鹭码头"}
    gate = host._gate_tool_call
    observed = []

    async def check(**kwargs):
        observed.append(current_deadline())
        return await gate(**kwargs)

    async def inspect(*args, **kwargs):
        observed.append(current_deadline())
        return recall()

    monkeypatch.setattr(host, "_gate_tool_call", check)
    retrieve.side_effect = inspect
    started = time.monotonic()
    parent = Deadline.after(parent_seconds, source="owner") if parent_seconds else None
    if parent is None:
        result = await run(chat_runtime, query)
    else:
        result = await parent.run(lambda: run(chat_runtime, query))
    assert result.status == "completed" and len(observed) == 2
    admission, dispatched = observed
    assert admission is not None and admission is dispatched
    if parent:
        assert admission is parent
    else:
        assert admission.source == "retained_memory"
        assert started + 25 <= admission.expires_at <= time.monotonic() + 25
    assert current_deadline() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["permission", "retrieval"])
async def test_timeout_releases_pending_read(runtime, monkeypatch, phase):
    cancelled = asyncio.Event()

    async def wait(*args, **kwargs):
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()

    if phase == "permission":
        monkeypatch.setattr(runtime[0], "_gate_tool_call", wait)
    else:
        runtime[1].side_effect = wait
    monkeypatch.setattr("magi.memory.retrieval_budget._RETAINED_READ_SECONDS", 0.25)
    result = await run(runtime)
    assert cancelled.is_set()
    assert result.failure_reason == "lookup_timeout" and "超时" in result.content
    assert runtime[1].await_count == int(phase == "retrieval")
    assert current_deadline() is None


@pytest.mark.asyncio
async def test_cancellation_discards_a_late_success(runtime):
    token = EventCancelToken()

    async def finish(*args, **kwargs):
        token.cancel()
        return recall()

    runtime[1].side_effect = finish
    result = await run(runtime, token=token)
    assert result.status == "cancelled" and not result.content and not result.message_payload


@pytest.mark.asyncio
async def test_policy_denial_is_not_retried(runtime, monkeypatch):
    async def deny(*, tool_call, **_):
        return ToolCallResult(tool_call.id, tool_call.name, False, error_code="PERMISSION_DENIED")

    monkeypatch.setattr(runtime[0], "_gate_tool_call", deny)
    result = await run(runtime)
    assert "权限" in result.content
    runtime[1].assert_not_awaited()


async def run_owner_handler(runtime, question):
    from magi.chat.task_agent.prompt_service import ChatPromptService
    from magi.chat.task_agent.memory_access import turn_memory_use
    from magi.memory.use_context import bind_use
    from magi.context import ContextAssemblyService, PromptContextAssembler, PromptContextRenderer

    host, _ = runtime
    context, admission = admit(question)
    context.recent_tool_errors = []
    context.streaming_chat_enabled = True
    admission.capability_resolution = CapabilityResolver(host.tool_registry).resolve()
    implicit = AsyncMock()
    handler = AgentRunHandler(chat_dependencies(
        notify_control_ready=AsyncMock(), background_launch_service=None, model_context_port_factory=None,
        run_plan_store=SimpleNamespace(current_run_plan=lambda session, run_id: None),
        function_calling_orchestrator=host, prompt_service=ChatPromptService(),
        context_service=ContextAssemblyService(
            agent_id="owner", agent_type="chat", prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(), retrieval_memory_provider=implicit,
        ),
    ))
    request = await handler.build_request(ChatExecutionRequest(
        mode=None, context=context, admission=admission,
        capabilities=CapabilitySelection(
            tools=list(admission.capability_resolution.initial_exposed_tools), reasoning="registered tools",
        ),
    ))
    assert "memory_query" in request.capabilities.tools
    context.control = null_run_control()
    context.active_persona_id = None
    with bind_use(await turn_memory_use(context, None)) as use:
        assert use.explicit_lookup
        result = await handler.execute(request)
    implicit.assert_not_awaited()
    assert result.streamed is False and result.turn_id == "turn"
    assert result.execution_outcome["status"] == "completed"
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "detail"), [
    (QUESTION, "青鹭码头"), (SONG, "芦苇与白雁"), (PRIVATE, "粉色长廊"), (PRIVATE, None),
    (CAMERA, "蓝色背包"), (CAMERA, None),
])
async def test_registered_query_finds_a_real_record_in_another_session(
    runtime, tmp_path, monkeypatch, question, detail,
):
    from _shared.memory_schema import apply_memory_shared_schema
    from _shared.memory_stores import build_memory_store
    from _shared.personal_retrieval import personal_port
    from magi.bootstrap.tool_capabilities import _HostMemoryQueryPort
    from magi.chat.projector import ChatProjector
    from magi.config.memory_models import PrivacyFilterSettings
    from magi.memory.event_translation import translate
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService
    from magi.memory.unified_store import MemoryStoreTuning

    memory_db = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(memory_db)
    memory = build_memory_store(
        persist_dir=str(tmp_path), l1_db_path=str(tmp_path / "l1.db"), memory_db_path=memory_db,
        enable_l0=False, enable_l2=False, enable_l3=False, enable_l4=False,
        tuning=MemoryStoreTuning(enable_l1_vectors=False, async_embeddings=False),
    )

    class Bus:
        async def publish(self, event):
            await memory.ingest_event(translate(event))
            return True

    await memory.initialize()
    try:
        notes = [
            ("9月2日，我在南栖岛等最后一班船，那晚风很大。回程耳机里一直在放橘洲的《芦苇与白雁》。", 1788343200000),
            ("我今天再次去了南栖岛，冬季夜航已经改线，最后一班船现在从青鹭码头出发。", 1796817600000),
            (QUESTION, 1796817610000),
            ("我在雪岭山谷的储物柜在粉色长廊拐角处。https://private.invalid/info", 1796817620000),
        ]
        if question == CAMERA:
            notes = [("我的租房合同放在第二个抽屉。", 1796817600000)]
            if detail is not None:
                notes.append(("我的相机放在蓝色背包里。", 1796817610000))
        for index, (note, timestamp) in enumerate(notes):
            await ChatProjector(event_bus=Bus()).project_user_message(
                message_id=f"ferry-note-{index}", session_id="earlier", turn_id=f"turn-{index}",
                user_id="owner", created_at_ms=timestamp, content=note,
            )
        settings = PrivacyFilterSettings(blocked_domain_patterns=["private.invalid"])
        monkeypatch.setattr("magi.memory.privacy_filter.resolve_privacy_filter_settings", lambda *_: settings)
        for module in ("model_egress", "service_postprocessing", "service_backstops"):
            monkeypatch.setattr(
                f"magi.memory.hybrid_retrieval.{module}.is_active_chat_llm_local",
                lambda: question == PRIVATE and detail is not None,
            )
        query = _HostMemoryQueryPort()
        from magi.memory.hybrid_retrieval.models import RetrievalConfig

        # This fixture controls only semantic selection. The record must actually be retrieved.
        prompts = []

        async def review(*, messages, event_context, **kwargs):
            prompts.append(messages)
            assert event_context["request_kind"] == "memory:grounding_filter"
            candidates = json.loads(messages[0]["content"])["candidates"]
            literals = {QUESTION: ["青鹭码头"], SONG: ["芦苇与白雁", "橘洲"], CAMERA: ["蓝色背包"], PRIVATE: ["粉色长廊"]}
            support = [
                {"idx": row["idx"], "value": value, "format": "text", "relation": "direct", "slot": slot}
                for slot, value in enumerate(literals[question], 1)
                for row in candidates if value in row["content"]
            ]
            return json.dumps({"complete": len(support) == len(literals[question]), "usable": False, "support": support})

        query._service = HybridRetrievalService(
            memory, llm_provider_bridge=SimpleNamespace(chat=review),
            config=RetrievalConfig(intent_decider_llm_enabled=False, query_expansion_enabled=False),
        )
        caps = ToolCapabilities(memory_query=query, personal_retrieval=personal_port(query, owner="owner"))
        monkeypatch.setattr(
            "magi.agent.execution.function_calling._registered_tool_execution.build_tool_capabilities", lambda: caps,
        )
        result = await run_owner_handler(runtime, question)
        assert "private.invalid" not in str(prompts)
        if detail is None:
            if question == CAMERA:
                assert "抽屉" not in result.response_text and "合同" not in result.response_text
                assert not result.message_payload.get("recalled_memories"), result
                assert "无法使用" not in result.response_text and "失败" not in result.response_text
            assert "粉色长廊" not in str(result) and "private.invalid" not in str(result)
            return
        if question != PRIVATE:
            assert detail in result.response_text, result
        citation = result.message_payload["recalled_memories"][0]
        assert detail in citation["statement"]
        assert citation["record_ref"]["kind"] == "event"
        assert citation["evidence_event_ids"] == [citation["record_ref"]["id"]]
    finally:
        await memory.shutdown()


@pytest.mark.parametrize("text", [
    "请不要查我的记录，先说说你会怎么做。", "不要查", "这次别看我的笔记", "先不要搜索我的历史记录",
    "先聊聊，不用查我的记忆。", "查我的记忆，等一下，先别查。", "Don't search my records.",
    "Please do not check my notes.", "Hi, don’t use my saved memories.",
])
def test_declining_a_lookup_disables_new_reads_for_this_turn(text):
    decision = admit(text)[1]
    assert not decision.allow_memory_lookup
    assert decision.initial_read is None or decision.initial_read.respond is None


@pytest.mark.parametrize("text", [
    "他说‘不要查我的记忆’是什么意思？", "Don't search the web. What did I write yesterday?",
    "不要用红色的标签。", "先别发邮件，只查聊天。", "别查网页，查我上次的记录。",
    "Stop checking the weather.", "Don't email my notes.", "Do not call the restaurant.",
    "Explain 'Stop searching my email.'", "Do not use mail merge.",
    "要不要查我的记录？", "别查天气，改查我的行程。", "不要查别人的账号。", "你好",
])
def test_mentions_and_unrelated_negations_do_not_disable_memory(text):
    assert admit(text)[1].allow_memory_lookup


@pytest.mark.parametrize("question", [
    "我小时候在店里坐什么？", "我的日记里写了谁？",
    "上周我读的那篇散文，作者叫什么？",
    "想起上次听的那首歌，谁唱的？",
    "我相册里那张草原的照片是在哪拍的？",
    "我之前把图标改成了青色，是在哪个分支提交的？",
    "你还记得我那次在早会当场卡住，你当时怎么回我的？",
    "我当场卡了好一会儿，你当时怎么回复我的？",
    "How did you respond to my bicycle story?",
    "What title did I give the draft last week?",
    "Which club was on the badge in my photos?",
    "Who was my first skating coach?",
])
def test_natural_question_requires_evidence_without_becoming_an_explicit_command(question):
    decision = admit(question)[1]
    assert decision.requires_memory_evidence and decision.allow_memory_lookup
    assert decision.initial_read is None or decision.initial_read.respond is None
    assert decision.run_kind == "unified_agent_run"


@pytest.mark.parametrize("question", [
    "你当时怎么回我的？", "你还记得你当时怎么回我的？", "What did you reply?",
    "我想知道你是怎么回家的？", "把“我卡住时你怎么回我的”翻译成英文。",
    "我那次当众卡住，你当时怎么回我的？然后帮我写封信。", "假如我当场卡住，你怎么回我？",
    "我小时候住过农村，你觉得适合写什么故事？",
    "我上次喝了咖啡，咖啡因有什么作用？", "我最近听歌，推荐几首吧。", "我上次去跑步，应该怎么拉伸？",
    "我日历里下次审核是几点？然后帮我叫车", "我上次去了哪？只查工作账号",
    "我刚看了病，吃饭要注意什么？", "Who said ‘What did I read last night’?",
    "Where did I park yesterday, check only my notes?", "Where did I park yesterday, only search my journal?",
    "翻译‘我上次去了哪里？’", "“我昨天看过哪本书？”里的谓语是哪个？",
    "How do I change the timezone of my calendar?", "How much flour do I need for scones?",
    "How could I build a radio?", "If I had a boat, what would I name it?",
    "Where did I leave the book? Then write a poem.", "What did I read? Search only in this account.",
    "Translate 'What did I watch yesterday?' into German.", "What did I say about this? Explain the grammar.",
    "请查我的记录，我上次看了哪部电影？",
])
def test_no_host_fact_check_for_advice_examples_scope_or_mixed_requests(question):
    read = admit(question)[1].initial_read
    assert read is None or read.respond is not None


@pytest.mark.parametrize("text", [
    "先不看记录，我上次去了哪？", "不许调取记录", "Where did I park, based only on this message?",
    "Can you answer without a lookup?", "请勿检索我的记忆，我上次去了哪？", "别调用任何工具，我上次拍的照片是在哪儿？",
    "我上次去了哪，别检索之前的聊天记录", "Where did I park yesterday, no memory lookup please?",
    "Where did I park yesterday without looking it up?", "Where did I park yesterday, using only the current message?",
    "我上次拍的照片在哪，但不要查我的记录", "我昨天去了哪？只看这条消息，禁止检索任何历史信息。",
    "不要调用记忆，也别查我的日历。明天的会议几点？", "请别查我的相册。",
    "What did I watch without looking at my history?", "Who did I meet, but don't consult saved memories?",
    "Without checking any personal records, where did I go?", "Use only this sentence. What did I hear?",
])
def test_personal_question_cannot_override_a_refusal(text):
    decision = admit(text)[1]
    assert not decision.allow_memory_lookup and not decision.requires_memory_evidence


@pytest.mark.parametrize("extras", [
    {"source": "group"}, {"reply_to_message_id": "r"}, {"first_context": {"data": "context"}},
    {"attachments": [{"id": "a"}]}, {"recall_feedback": object()}, {"personal_task_id": "t"},
    {"skill_invocation": {"name": "example"}}, {"run_disposition": "steer"},
])
def test_host_fact_check_requires_standalone_owner_input(extras):
    assert not admit("Where did I park last night?", **extras)[1].requires_memory_evidence


@pytest.mark.parametrize("field", ["user_id", "session_id", "latest_user_message"])
def test_host_fact_check_requires_matching_ingress(field):
    context, _ = admit("Where did I park last night?")
    setattr(context, field, "replaced")
    assert not ChatTurnAdmissionService().resolve(context).requires_memory_evidence


@pytest.mark.asyncio
async def test_personal_fact_uses_governed_first_read_and_model_for_reply(chat_runtime):
    host, retrieve = chat_runtime
    retrieve.return_value = _guided()
    question = "我之前看的冬季轮渡改线后，从哪坐船？"
    host._call_llm_with_tools.return_value = {"content": "改线后从青鹭码头出发。"}
    outcome = await run(chat_runtime, question)
    assert outcome.succeeded and outcome.iterations == 2
    assert outcome.content == "改线后从青鹭码头出发。"
    retrieve.assert_awaited_once()
    host.permission_gateway.gate.assert_awaited_once()
    host._call_llm_with_tools.assert_awaited_once()
    req = retrieve.await_args.args[0]
    assert req.query == req.exclude_user_text == question
    assert req.user_id == "owner"
    assert retrieve.await_args.kwargs["retrieval_policy"] == "memory_only"
    messages = host._call_llm_with_tools.await_args.kwargs["messages"]
    pairs = [msg for msg in messages if msg["role"] == "tool"]
    assert len(pairs) == 1
    assistant = messages[messages.index(pairs[0]) - 1]
    call = assistant["tool_calls"][0]
    assert assistant["role"] == "assistant" and call["id"] == pairs[0]["tool_call_id"]
    assert json.loads(call["function"]["arguments"]) == {"query": question, "retrieval_policy": "memory_only"}
    assert "青鹭码头" in pairs[0]["content"] and "旧码头" not in pairs[0]["content"]
    assert [item["record_ref"]["id"] for item in outcome.message_payload["recalled_memories"]] == ["note-2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [QUESTION, "我之前看的冬季轮渡改线后，从哪坐船？"])
async def test_conflicting_bound_values_stop_before_the_model_can_pick_one(runtime, question):
    conflict = _guided("clarify", "contextual", "conflicting_records")
    conflict["recall"]["fact_limit"] = "conflicting_fact_values"
    runtime[1].return_value = conflict
    outcome = await run(runtime, question)
    assert outcome.status == "blocked"
    assert outcome.failure_reason == "lookup_ambiguous"
    assert "你指的是" in outcome.content
    assert "青鹭码头" not in outcome.content and not outcome.message_payload


@pytest.mark.asyncio
async def test_host_first_read_respects_denial_without_invoking_provider(runtime, monkeypatch):
    async def deny(*, tool_call, **_):
        return ToolCallResult(tool_call.id, tool_call.name, False, error_code="PERMISSION_DENIED")

    monkeypatch.setattr(runtime[0], "_gate_tool_call", deny)
    result = await run(runtime, "Where did I leave my watch?")
    assert "权限" in result.content and not result.message_payload
    runtime[1].assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("question,tools", [
    ("My phone was stolen. Where did I leave my watch?", True),
    ("我手机被盗了，我上次提交的累计金额是多少？", True),
    ("How are you?", True),
    ("Where did I leave my watch?", False),
    ("Where did I leave my watch? Don't look through my records.", True),
])
async def test_no_forced_read_for_priority_turns_or_missing_capability(chat_runtime, question, tools):
    host, retrieve = chat_runtime
    host._call_llm_with_tools.return_value = {"content": "Hello."}
    result = await run(chat_runtime, question, tools=tools)
    assert result.content == "Hello."
    retrieve.assert_not_awaited()
    host._call_llm_with_tools.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [
    "想和你核对一下我给明天安排了什么，我从没提过的就别猜。",
    "我明天有什么安排？", "下周三我有预约吗？", "我们26号的行程有哪些？",
    "What plans do I have tomorrow?", "What do we have scheduled for next Tuesday?",
    "Do I have any appointments today?",
])
async def test_existing_plan_question_verifies_the_original_detail(chat_runtime, question):
    host, retrieve = chat_runtime
    retrieve.return_value = recall("我明天下午准备去修琴。")
    host._call_llm_with_tools.return_value = {"content": "你说过下午要去修琴。"}
    result = await run(chat_runtime, question)
    assert result.succeeded and "修琴" in result.content
    retrieve.assert_awaited_once()
    assert retrieve.await_args.args[0].query == question
    assert retrieve.await_args.kwargs["retrieval_policy"] == "memory_only"


@pytest.mark.parametrize("question", [
    "我明天应该安排什么？", "帮我安排一下明天好吗？", "我安排了什么？只查待办",
    "我给明天安排了什么，别查我的记录。", "请翻译我给明天安排了什么。",
    "我明天有什么安排，只看待办。", "我明天有什么安排？别翻记录。", "我明天有什么安排建议？",
    "明天你有什么安排？", "我明天有什么安排就告诉你。", "我想知道你明天有什么安排。",
    "What plans do I have tomorrow, only in my calendar?", "Do I have any plans tomorrow, then book a taxi.",
    "What plans should I make for tomorrow?", "Do you have any appointments today?",
    "What did I plan for Monday, tasks only?", "What did I plan for Monday, only my to-dos?",
])
def test_plan_advice_or_restriction_does_not_initiate_a_lookup(question):
    read = admit(question)[1].initial_read
    assert read is None or read.respond is not None


@pytest.mark.asyncio
async def test_declined_lookup_cannot_release_records_or_create_observations(chat_runtime):
    host, retrieve = chat_runtime
    text = "只凭这段对话，我还不能确定。"
    host._call_llm_with_tools.return_value = {
        "content": text, "assistant_message": {"role": "assistant", "content": text}
    }
    result = await run(chat_runtime, "别翻我的记录。你知道我喜欢什么吗？", tools=False)
    assert result.succeeded and result.content == text
    messages = host._call_llm_with_tools.await_args.kwargs["messages"]
    assert not any(message.get("role") == "tool" for message in messages)
    assert not result.effects.applied
    retrieve.assert_not_awaited()
    host._call_llm_with_tools.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("register", ["chat", "emotional", "crisis"])
async def test_register_alone_cannot_revoke_a_first_read(chat_runtime, register):
    host, retrieve = chat_runtime
    retrieve.return_value = recall("I left my watch at home.")
    host._call_llm_with_tools.return_value = {"content": "You left your watch at home."}
    result = await run(
        chat_runtime, "Where did I leave my watch?",
        persona_plan=PersonaTurnPlan("test", register=register),
    )
    assert result.succeeded
    retrieve.assert_awaited_once()
    host._call_llm_with_tools.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("persona", sorted((Path(__file__).resolve().parents[2] / "personalities/zh").glob("*.json")),
                         ids=lambda path: path.stem)
@pytest.mark.parametrize("question", [
    "我上次提交的金额是多少？", "我上次提交的累计金额是多少？", "我今天好累，我上次提交的金额是多少？",
])
async def test_all_builtin_personas_verify_eligible_facts_before_answering(chat_runtime, persona, question):
    from magi.personality.loader import PersonalityConfig
    from magi.personality.turn_planner import PersonaTurnPlanner

    plan = PersonaTurnPlanner().build_plan(
        config=PersonalityConfig.from_dict(json.loads(persona.read_text(encoding="utf-8"))),
        user_message=question, scenario="chat", task_category="chat",
    )
    if "累计" in question:
        assert plan.register != "emotional"
    host, retrieve = chat_runtime
    retrieve.return_value = recall("我上次提交的金额是 123 元。")
    host._call_llm_with_tools.return_value = {"content": "你说过上次提交了 123 元。"}
    result = await run(
        chat_runtime, question,
        persona_plan=plan,
    )
    assert result.succeeded
    retrieve.assert_awaited_once()
    assert retrieve.await_args.args[0].query == question
    host._call_llm_with_tools.assert_awaited_once()
    assert any(item["role"] == "tool" for item in host._call_llm_with_tools.await_args.kwargs["messages"])


@pytest.mark.parametrize("field", ["user_id", "session_id", "latest_user_message"])
@pytest.mark.parametrize("question", [QUESTION, "Where did I leave my watch?"])
def test_host_lookup_requires_an_exact_turn_binding(field, question):
    context, _ = admit(question)
    setattr(context, field, "different")
    decision = ChatTurnAdmissionService().resolve(context)
    assert decision.initial_read is None

@pytest.mark.asyncio
@pytest.mark.parametrize("question", [
    "只查聊天记录，把上周的会议内容整理成周报",
    "请仅从我们的对话中找我上次提到的衣服",
    "我上次说选哪个？这次只看我们之前的聊天。",
    "Use only our chat history to draft a reply.",
    "Can you check our conversations only, then write a summary?",
])
@pytest.mark.parametrize("policy", ["query_only", "chat_association"])
async def test_owner_can_narrow_both_chat_and_later_tool_calls_to_conversation(monkeypatch, question, policy):
    from magi.config import get_config
    from magi.chat.task_agent.memory_access import turn_memory_use
    from magi.memory.use_context import bind_use, model_lookup

    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", policy)
    context, _ = admit(question)
    context.active_persona_id = None
    use = await turn_memory_use(context, None)
    assert use.permits_private("owner") and not use.allows_external
    with bind_use(use):
        async with model_lookup("owner") as lookup:
            assert not lookup.allows_external and lookup.chat_only
            assert lookup.allows_event({"user_id": "owner", "source": "chat"})
            assert not lookup.allows_event({"user_id": "owner", "source": "mail"})
            assert not lookup.allows_event({"user_id": "owner", "source": "chat",
                                            "metadata_json": {"source_connection_id": "import"}})
    context, _ = admit("聊聊我的相册")
    context.active_persona_id = None
    assert (await turn_memory_use(context, None)).allows_external == (policy == "chat_association")

@pytest.mark.asyncio
async def test_owner_selection_drives_one_composite_read_and_is_revocable_between_dispatches():
    from dataclasses import replace

    from magi.core.record_selection import RecordSelection, RecordSource
    from magi.chat.task_agent.memory_access import turn_memory_use
    from magi.memory.use_context import bind_use, model_lookup

    source = RecordSource(connection_id="A", source_name="mail", connection_revision=1)
    selection = RecordSelection(include_chat=False, sources=(source,), start=100, end=200)
    context, decision = admit("把上周的决定整理成一份周报。", record_selection=selection)
    assert decision.initial_read and not decision.initial_read.respond
    context.active_persona_id = None
    active = {source: "inbox"}
    use = await turn_memory_use(context, None, resolve_source=active.get)
    assert not use.allows_external and use.explicit_lookup
    assert use.cache_partition != replace(use, records=None).cache_partition
    event = {"source": "mail", "user_id": "owner", "timestamp": 100,
             "metadata": {"source_connection_id": "A", "source_id": "inbox"}}
    with bind_use(use):
        with pytest.raises(PermissionError):
            with bind_use(replace(use, records=None)):
                pytest.fail("Nested scope was widened")
        async with model_lookup("owner") as read:
            assert read.allows_event(event)
            assert read.allows_event({**event, "timestamp": 199.999})
            for fields in [
                {"timestamp": 200}, {"timestamp": 99}, {"timestamp": None}, {"user_id": "another"},
                {"metadata": {"source_connection_id": "B", "source_id": "inbox"}},
                {"metadata": {"source_connection_id": "A", "source_id": "photos"}},
                {"source": "chat", "metadata": {}},
            ]:
                assert not read.allows_event({**event, **fields})
        active.clear()
        with pytest.raises(RuntimeError, match="authorization changed"):
            await use.recheck()
    assert admit("按记录补充这张表", record_selection=selection, attachments=[{"id": "table"}])[1].requires_memory_evidence
    assert not admit("不要查记忆，直接起草", record_selection=selection)[1].allow_memory_lookup
    assert not admit("不要查记忆，直接起草", record_selection=selection)[1].requires_memory_evidence

@pytest.mark.asyncio
@pytest.mark.parametrize(("instruction", "allowed"), [
    ("把预约号传给标签预览，无法确定则不要调用，告诉我原因。", True),
    ("先看所选资料，不能确认就别调用。", True),
    ("先看所选资料，无法确定则不要调用工具。", False),
    ("查不到就不要调用记忆。", False),
    ("不要调用。", False),
    ("不确定就别查。", False),
    ("别读取记录。如无法确定则不要调用。", False),
    ("别查了，直接起草。", False),
    ("先别看我的邮箱。", False),
    ("先别再翻我的旧照片了。", False),
    ("我上次订的哪家酒店？不要读取私人资料。", False),
    ("I said stop searching my saved records.", False),
    ("Stop searching.", False),
    ("Do not consult my emails.", False),
    ("Don't read my mail. Just draft the label.", False),
    ("不要调用 memory_query，直接起草。", False),
    ("Do not call memory_query. Just draft a label.", False),
    ("只看这句话，直接起草。", False),
])
async def test_selected_lookup_respects_explicit_refusal_before_resolving_sources(instruction, allowed):
    from magi.chat.task_agent.memory_access import turn_memory_use
    from magi.core.record_selection import RecordSelection, RecordSource

    source = RecordSource(source_name="notes", connection_id="private", connection_revision=1)
    selection = RecordSelection(include_chat=False, sources=(source,))
    context, decision = admit(instruction, record_selection=selection)
    context.active_persona_id = None
    touched = []
    use = await turn_memory_use(context, None, resolve_source=lambda value: touched.append(value) or "id")
    assert bool(touched) is allowed
    assert decision.allow_memory_lookup is allowed
    assert decision.requires_memory_evidence is allowed
    assert use.explicit_lookup is allowed
    if not allowed:
        assert not use.permits_private("owner")
    else:
        assert not admit(instruction)[1].allow_memory_lookup


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "请根据我上次说的票号，帮我做一个预览。没找到就停下来。",
    "按我之前告诉你的尺寸，写一份采购草稿。",
    "Based on what I told you last time, draft a label.",
    "Use the size I gave you earlier to prepare a preview.",
])
async def test_requested_prior_user_statement_is_read_without_elevating_scope(text):
    from magi.chat.task_agent.memory_access import turn_memory_use

    context, decision = admit(text)
    context.active_persona_id = None
    use = await turn_memory_use(context, None)
    assert decision.initial_read and not decision.initial_read.respond
    assert use.chat_only and not use.explicit_lookup
    assert not admit(text, reply_to_message_id="another")[1].requires_memory_evidence


@pytest.mark.parametrize("text", [
    "据说我上次说的那句话很有趣", "按照我说的做一张表", "翻译：根据我上次说的资料做预览",
    "请根据我上次说的内容起草，别查我的记录。", "请根据我上次说的密码生成报告",
    "Imagine using what I told you last time.", "Use the password I gave you earlier.",
    "Based on what I told you last time, do not read my history.",
])
def test_ordinary_hypothetical_or_restricted_task_does_not_oblige_read(text):
    assert not admit(text)[1].requires_memory_evidence


@pytest.mark.asyncio
@pytest.mark.parametrize(("full_task", "operand"), [
    ("查我的记录，南栖岛冬季夜航，列成表格。", "南栖岛冬季夜航"),
    (QUESTION + "帮我生成一份两段的出行说明。", "南栖岛冬季改线后从哪里坐船？"),
    (QUESTION + "分两行回复。", "南栖岛冬季改线后从哪里坐船？"),
    ("查我的记录，南栖岛，保存到 route.txt。", "南栖岛"),
    ("Check my notes for the ferry and make a two-column table.", "the ferry"),
    ("查我的记录，“北城，南港”，列成两行。", "“北城，南港”"),
    ("查我的记录，‘北城，南港’，分成两列。", "‘北城，南港’"),
    ('Check my notes for "north, then south" and produce a table.', '"north, then south"'),
    ("查我的记录，南栖岛冬季从哪里坐船并按日期排序？", "南栖岛冬季从哪里坐船"),
    ("查我的记录，南栖岛冬季从哪里坐船并保存到 route.txt？", "南栖岛冬季从哪里坐船"),
    ("查我的记录，南栖岛冬季从哪里坐船？可否整理成哪几列？", "南栖岛冬季从哪里坐船？"),
    ("查我的记录，南栖岛冬季从哪里坐船用两行回复？", "南栖岛冬季从哪里坐船"),
])
async def test_a_search_operand_never_replaces_the_owning_task(chat_runtime, full_task, operand):
    host, retrieve = chat_runtime
    retrieve.return_value = _guided()
    host._call_llm_with_tools.return_value = {"content": "| Departure |\n|---|\n| 青鹭码头 |"}
    outcome = await run(chat_runtime, full_task)
    retrieve.assert_awaited_once()
    assert retrieve.await_args.args[0].query == operand
    host._call_llm_with_tools.assert_awaited_once()
    messages = host._call_llm_with_tools.await_args.kwargs["messages"]
    assert any(m["role"] == "user" and full_task in str(m) for m in messages)
    assert any(m["role"] == "tool" and "青鹭码头" in str(m) for m in messages)
    # A table is a text response. With only memory_query offered, no saved file exists.
    assert "Departure" in outcome.content
    assert outcome.effects.applied == 0 and outcome.effects.uncertain == 0
    assert not any(tool["function"]["name"] == "file_write" for tool in host._call_llm_with_tools.await_args.kwargs["tools"])


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [QUESTION, "我之前看的冬季轮渡改线后，从哪坐船？"])
@pytest.mark.parametrize("when", ["before", "during"])
async def test_supplement_continues_the_same_read_once(chat_runtime, question, when):
    from magi.control.run_control import RunInputMessage

    host, retrieve = chat_runtime
    control, inputs = scripted_control()
    message = RunInputMessage(content="请用英文回答。")

    async def lookup(*args, **kwargs):
        if when == "during":
            inputs.append(message)
        return _guided()

    if when == "before":
        inputs.append(message)
    retrieve.side_effect = lookup
    host._call_llm_with_tools.return_value = {"content": "The ferry leaves from Qinglu."}
    result = await run(chat_runtime, question, control=control)
    assert result.succeeded and result.content.startswith("The ferry")
    retrieve.assert_awaited_once()
    host._call_llm_with_tools.assert_awaited_once()
    messages = host._call_llm_with_tools.await_args.kwargs["messages"]
    assert any(m["role"] == "tool" and "青鹭码头" in str(m) for m in messages)
    assert sum(m["role"] == "user" and m["content"] == message.content for m in messages) == 1
    assert control.input_queue.is_empty()


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [
    "我上次提交的金额是多少？", "我今天好累。我上次提交的金额是多少？",
    "我今天好累，我上次提交的金额是多少？", "我上次提交的“差旅费”金额是多少？",
    "我上次提交的金额是多少？" + " 请注意当时的明细。" * 40,
    "I feel tired. What amount did I submit for ‘travel’ last time?",
    "I feel tired, what amount did I submit for travel last time?",
])
@pytest.mark.parametrize("policy", ["query_only", "chat_association"])
async def test_need_for_evidence_is_independent_of_source_authority(monkeypatch, question, policy):
    from magi.chat.task_agent.memory_access import turn_memory_use
    from magi.config import get_config
    from magi.memory.use_context import bind_use, model_lookup

    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", policy)
    context, decision = admit(question)
    context.active_persona_id = None
    assert decision.initial_read.query == question and decision.initial_read.respond is None
    with bind_use(await turn_memory_use(context, None)) as use:
        assert not use.explicit_lookup
        async with model_lookup("owner") as check:
            assert check.allows_external is (policy == "chat_association")


@pytest.mark.asyncio
@pytest.mark.parametrize("question,read,external", [
    ("只查聊天，我上次提交的金额是多少？", True, False),
    ("不要查我的记录，我上次提交的金额是多少？", False, False),
    ("请查我的记录，我上次提交的金额是多少？", True, True),
    ("Check my notes for the trip and make a table.", True, True),
    ("Check my records and write an email.", False, False),
    ("Check my records, draft a message.", False, False),
    ("查我的记录，帮我写一段话。", False, False),
    ("查我的记录，起草一封信。", False, False),
    ("查我的记录，“起草一封信”。", True, True),
    ('Search my notes for "draft a message".', True, True),
    ('Search my records for "", then draft a message.', False, False),
    ("请查我的记录，然后帮我写一段话。", False, False),
    ("帮我回忆我上次看了什么电影", True, False),
    ("翻译“我上次提交的金额是多少？”", False, False),
    ("‘Check my records for the trip’", False, False),
    ("He said “check my records”. What does this mean?", False, False),
    ("我的手机被盗了。我上次提交的金额是多少？", False, False),
])
async def test_query_only_requires_the_owners_actual_scope(monkeypatch, question, read, external):
    from magi.chat.task_agent.memory_access import turn_memory_use
    from magi.config import get_config
    from magi.memory.use_context import bind_use, model_lookup

    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", "query_only")
    context, decision = admit(question)
    context.active_persona_id = None
    assert decision.requires_memory_evidence is read
    with bind_use(await turn_memory_use(context, None)) as use:
        assert not use.allows_external
        if decision.allow_memory_lookup:
            async with model_lookup("owner") as check:
                assert check.allows_external is external
        else:
            assert not use.permits_private("owner")


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "查我的记录，“”。", 'Search my notes for ""', "查我的记录，「   」", "查我的记录，` `",
])
async def test_empty_literal_has_no_query_or_external_scope(runtime, text):
    from magi.chat.task_agent.memory_access import turn_memory_use

    context, decision = admit(text)
    assert decision.initial_read.query == ""
    use = await turn_memory_use(context, None)
    assert not use.explicit_lookup
    host, retrieve = runtime
    await run(runtime, text)
    retrieve.assert_not_awaited()
    host.permission_gateway.gate.assert_not_awaited()


@pytest.mark.parametrize(("text", "term"), [
    ("查我的记录，“南窗，北城”。", "“南窗，北城”"),
    ("查我的记录，‘怎么用 A’。", "‘怎么用 A’"),
    ("查我的记录，我上次在哪里买的“记录，时间”？", "我上次在哪里买的“记录，时间”？"),
    ('Search my notes for "and then".', '"and then"'),
    ("查我的记录，我上次提交的金额是多少？", "我上次提交的金额是多少？"),
    (SONG, "9 月 2 日听了哪首歌，谁唱的？"),
])
def test_only_a_complete_single_lookup_may_answer_from_a_quoted_operand(text, term):
    read = admit(text)[1].initial_read
    assert read and read.respond and read.query == term


@pytest.mark.parametrize("text", [
    "Check my notes for the winter ferry as a table.",
    "Check my records for the winter ferry to plan a weekend.",
    "Check my notes: what is the price of each item in JSON?",
    "查我的记录，谁唱的？我要给谁发消息？",
    "查我的记录，哪天出发？明天几点提醒我？",
    "请查我的记录，南栖岛从哪坐船再做计划？",
])
def test_more_than_one_sentence_or_an_adjunct_keeps_the_model_turn(text):
    read = admit(text)[1].initial_read
    assert read and read.respond is None


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [
    "查我的记录，谁给我发消息了？",
    "查我的记录，昨天我给谁发消息了？",
    "查我的记录，昨晚发给小王的是什么？",
    "查我的记录，我上次把文件发给谁了？",
    "查我的记录，昨天提醒我带伞的是谁？",
])
async def test_retrieving_a_previous_action_needs_no_new_effect_receipt(runtime, question):
    _, retrieve = runtime
    retrieve.return_value = recall("上次是小王。")
    result = await run(runtime, question)
    assert result.succeeded and result.delivery_status == "completed"
    assert "上次是小王" in result.content
    retrieve.assert_awaited_once()

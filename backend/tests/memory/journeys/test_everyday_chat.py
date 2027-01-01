"""Report ordinary chat prompt evidence separately from an explicit memory lookup."""

from __future__ import annotations

from magi.agent.task_agents.handlers.run_contracts import AgentRun
from magi.tools.registry_execution import ToolDispatch
import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse

import pytest

from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_memory_store
from _shared.personal_retrieval import personal_port
from _shared.user_projections import build_user_projection_repositories
from _shared.capability_tools import invoke_tool
from magi.agent.task_agents.handlers import (
    CapabilitySelection,
    ChatRuntimeContext,
    UserMessagePayload,
    IncomingFactKind,
    TurnAdmissionDecision,
)
from magi.bootstrap.tool_capabilities import _HostMemoryQueryPort
from magi.chat.projector import ChatProjector
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.context.service import _PromptPersonaMemory
from magi.core.tool_capabilities import ToolCapabilities
from magi.i18n import get_effective_language, language_context
from magi.personality.loader import PersonalityConfig
from magi.memory.event_translation import translate
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.tool_context_historical import compact_historical_recall
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.tools.registry import ToolRegistry
from magi.core.tool_context import ToolExecutionContext

PERSONA_PATH = Path(__file__).resolve().parents[3] / "personalities/zh/xiaoman.json"
USER = "local_user"
DAY = 86400
DIET = "记住我不吃香菜"
MOVE = "我上次搬家找的是青鹭搬运公司，他们把书柜也搬过来了。"
COLLEAGUE = "我同事林舟，平时我叫他老林，他和我一起值夜班。"
NEIGHBOR = "邻居林川也叫老林，他经常帮我收快递。"


async def project(memory, key, text, at):
    """Deliver a committed synthetic user message to the normal memory ingestion path."""
    receipts = []

    async def capture(event):
        receipts.append(await memory.ingest_event(translate(event)))
        return True

    await ChatProjector(event_bus=SimpleNamespace(publish=capture)).project_user_message(
        standalone_text=True,
        message_id=key,
        user_id=USER,
        session_id="source-conversation",
        turn_id=f"turn-{key}",
        content=text,
        created_at_ms=int(at * 1000),
    )
    (receipt,) = receipts
    return receipt


async def known_person(memory, key, text, at, *, name, predicate):
    """Prepare a known alias and relationship so this measures recall independently of extraction."""
    receipt = await project(memory, key, text, at)
    event_id = receipt["event_id"]
    catalog = memory.l2_entity_catalog
    person = await catalog.upsert_entity(
        entity_id=f"person:{key}",
        canonical_name=name,
        entity_type="person",
        source_event_ids=[event_id],
    )
    await catalog.add_alias(entity_id=person, alias_text="老林", source_event_ids=[event_id])
    await memory.l2.upsert_knowledge_edge(
        subject_id=f"user:{USER}",
        subject_type="user",
        predicate=predicate,
        object_id=person,
        object_type="person",
        evidence_event_ids=[event_id],
        observed_at=at,
        confidence=0.95,
        source_type="chat",
        evidence_text=text,
    )
    edges = await memory.l2.get_relationships(subject_id=f"user:{USER}", predicates=[predicate])
    assert any(e["object_id"] == person for e in edges)
    return event_id


async def probe(memory, shared_db, session, question, *, expected, names, adapter=None):
    service = HybridRetrievalService(memory)
    calls = []

    class ObservedRegistry(ToolRegistry):
        async def execute(self, dispatch: ToolDispatch, parameters, context):
            result = await super().execute(dispatch, parameters, context)
            calls.append({"args": parameters, "ok": result.success})
            return result

    config = PersonalityConfig.from_dict(json.loads(await asyncio.to_thread(PERSONA_PATH.read_text, encoding="utf-8")))
    persona = _PromptPersonaMemory(persona_id="xiaoman", persona_name=config.name, config=config)
    registry = ObservedRegistry()
    registry.register(MemoryQueryTool)
    with patch("magi.chat.task_agent.runtime_execution_builder.tool_registry", registry):
        agent = ChatTaskAgent(
            agent_id=USER,
            unified_memory=memory,
            hybrid_retrieval_service=service,
            llm_adapter=adapter,
            memory=persona,
            user_projection_repositories=build_user_projection_repositories(shared_db),
        )
    context = ChatRuntimeContext(
        agent_id=USER,
        agent_type="chat",
        user_id=USER,
        runtime_key=f"chat:{USER}",
        session_id=session,
        active_run=AgentRun(session, f"run-{session}"),
        conversation_history=[],
        history=[],
        latest_fact=None,
        recent_facts=[],
        batch_facts=[],
        latest_user_message=question,
        incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
        latest_payload=UserMessagePayload(USER, session, question),
    )
    tools = ["memory_query"]
    request = await agent.build_execution_request(
        context,
        TurnAdmissionDecision(run_kind="unified_agent_run", execution_mode=None),
        CapabilitySelection(tools=tools),
    )
    assert get_effective_language() == "zh-CN"
    assert "跟随对方的语言" in request.system_prompt
    port = _HostMemoryQueryPort()
    port._service = service
    capabilities = ToolCapabilities(memory_query=port, personal_retrieval=personal_port(port, owner=USER))
    tool_context = ToolExecutionContext(
        agent_id=USER,
        env_vars={"user_id": USER, "session_id": session},
        capabilities=capabilities,
    )
    result = await invoke_tool(MemoryQueryTool(), {"query": question, "limit": 5}, tool_context)
    assert result.success, result.error
    recall = result.data["recall"]
    findings = recall["findings"]
    matched = [
        row["memory_ref"]
        for row in findings
        if row.get("memory_ref") in expected
        and expected[row["memory_ref"]] in row.get("statement", "")
    ]
    row = {
        "scenario": session,
        "question": question,
        "implicit_terms": [name for name in names if name in request.working_context],
        "originals_in_top_five": len(set(matched)),
        "expected_originals": len(expected),
        "finding_text": [f["statement"] for f in findings],
        "answer": None,
    }
    if session == "diet-new-session":
        # This service has no verifier. The original must still be visible to the answering model.
        assert recall["answerability"] == "unreviewed" and recall["insufficient_evidence"]
        assert findings[0]["memory_ref"] in expected and "不吃香菜" in findings[0]["statement"]
        retry = await invoke_tool(MemoryQueryTool(), {"query": "记忆请求", "limit": 5}, tool_context)
        assert retry.success, retry.error
        row["saved_lookup_found_original"] = any(
            f["memory_ref"] in expected and expected[f["memory_ref"]] in f["statement"]
            for f in retry.data["recall"]["findings"]
        )
    if session == "same-nickname":
        assert recall["status"] == "ambiguous" and recall["insufficient_evidence"]
        assert recall["coverage"]["reason"] == "ambiguous_person_reference"
        page = compact_historical_recall(recall, max_items=5, max_text_chars=512)
        assert "clarify" in page and "identity_uncertain" in page
        assert all(term not in page for term in names)
    if session == "withdrawn-after-restart":
        assert recall["insufficient_evidence"]
    if adapter and os.environ.get("MAGI_EVERYDAY_ANSWER_MODE") == "agent":
        with patch("magi.tools.capabilities._provider", return_value=capabilities):
            execution = await agent.execute_request(context, request)
        row["answer"] = execution.response_text
        row["model_tool_calls"] = calls
        row["status"] = execution.execution_outcome["status"]
        row["answer_mode"] = "agent"
    elif adapter:
        from openai import APIError

        from magi.llm.output_limit import OutputLimitReached
        from magi.llm.provider_bridge import LLMProviderBridge

        messages = [
            {"role": "system", "content": text}
            for text in (
                request.runtime_world_state,
                request.working_context,
            )
            if text
        ]
        if session in {"known-person", "same-nickname"}:
            row["answer_mode"] = "ordinary_working_context"
        else:
            row["answer_mode"] = "supplied_tool_evidence"
            messages.append(
                {
                    "role": "system",
                    "content": "memory_query result\n" + json.dumps(recall, ensure_ascii=False),
                }
            )
        messages.append({"role": "user", "content": question})
        try:
            response = await LLMProviderBridge(adapter).chat_response(
                system_prompt=request.system_prompt,
                messages=messages,
                temperature=0,
                max_tokens=192,
            )
        except OutputLimitReached:
            # Record incomplete generation and run the rest of the controls.
            # The final assertion still fails on every incomplete answer.
            row["status"] = "output_limit"
        except APIError as exc:
            row["status"] = "provider_error"
            row["error"] = str(exc)
        else:
            row["answer"] = response.content
    print("EVERYDAY_CHAT", json.dumps(row, ensure_ascii=False))
    return row


@pytest.fixture
def chinese_language():
    with language_context("zh-CN"):
        yield


@pytest.mark.asyncio
@pytest.mark.usefixtures("bound_chat_reader", "chinese_language")
async def test_everyday_chat_memory(tmp_path):
    shared_db = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(shared_db)
    options = dict(
        persist_dir=str(tmp_path / "memory"),
        memory_db_path=shared_db,
        l1_db_path=str(tmp_path / "l1.db"),
    )
    memory = build_memory_store(**options)
    await memory.initialize(start_workers=False)
    adapter = None
    now = time.time()
    try:
        if os.environ.get("MAGI_LIVE_EVERYDAY_CHAT") == "1":
            from magi.db import run_upgrade_head
            from magi.utils.runtime import get_runtime_paths
            from magi.llm.openai import OpenAIAdapter

            run_upgrade_head(get_runtime_paths())
            url = os.environ["MAGI_EVAL_BASE_URL"]
            assert urlparse(url).hostname in {"localhost", "127.0.0.1", "::1"}
            adapter = OpenAIAdapter(
                api_key="local", model=os.environ["MAGI_EVAL_MODEL"], base_url=url
            )
        for i, text in enumerate(
            (
                "明天需要取快递。",
                "我的租房合同放在第二个抽屉。",
                "地铁卡办好续费了。",
                "午饭时同事介绍了附近新开的餐厅。",
                "周末去图书馆还书。",
                "下周的球赛订了票。",
                "明天给阳台上的绿植换土。",
            )
        ):
            await project(memory, f"noise-{i}", text, now - (i + 1) * DAY)
        diet = (await project(memory, "diet", DIET, now))["event_id"]
        assert (await memory.l1.get_user_visible_event(diet))["content"] == DIET
        diet_row = await probe(
            memory,
            shared_db,
            "diet-new-session",
            "我有什么忌口？",
            expected={diet: "不吃香菜"},
            names=["香菜"],
            adapter=adapter,
        )

        colleague = await known_person(
            memory, "colleague", COLLEAGUE, now - DAY, name="林舟", predicate="WORKS_WITH"
        )
        lin = "今天又跟老林吵架了。"
        unique = await probe(
            memory,
            shared_db,
            "known-person",
            lin,
            expected={colleague: "林舟"},
            names=["林舟", "同事", "林川", "邻居"],
            adapter=adapter,
        )
        neighbor = await known_person(
            memory, "neighbor", NEIGHBOR, now, name="林川", predicate="KNOWS"
        )
        ambiguous = await probe(
            memory,
            shared_db,
            "same-nickname",
            lin,
            expected={colleague: "林舟", neighbor: "林川"},
            names=["林舟", "同事", "林川", "邻居"],
            adapter=adapter,
        )

        move = (await project(memory, "move", MOVE, now - 750 * DAY))["event_id"]
        assert (await memory.l1.get_user_visible_event(move))["content"] == MOVE
        await project(
            memory, "estimate", "今天收到了星海搬家公司的报价，我还没有找他们搬过家。", now
        )
        old = await probe(
            memory,
            shared_db,
            "undated-move",
            "上次搬家找的是哪家公司？",
            expected={move: "青鹭"},
            names=["青鹭"],
            adapter=adapter,
        )

        pref = await memory.l2.upsert_assertion_candidate(
            {
                "entity_id": f"user:{USER}",
                "entity_type": "user",
                "trait_family": "preference_profile",
                "trait_name": "food_preference",
                "trait_value": "不吃香菜",
                "confidence_score": 0.9,
                "evidence_events": [diet],
                "first_inferred_at": now,
                "last_validated_at": now,
                "volatility_index": 0.1,
                "source_domain": "conversation",
                "inference_depth": "explicit",
                "validation_state": "stable",
                "temporal_scope": "stable",
                "decay_policy": "evidence_only",
            }
        )
        assert any(
            a["assertion_id"] == pref
            for a in await memory.l2.list_current_assertions(
                entity_id=f"user:{USER}",
                committed_only=False,
            )
        )
        assert await memory.forget_source_events([diet], reason="user_request") == 1
        await memory.shutdown()
        memory = build_memory_store(**options)
        await memory.initialize(start_workers=False)
        replay = await project(memory, "diet", DIET, now)
        assert replay.get("skip_reason") == "source_event_forgotten"
        assert await memory.l1.get_user_visible_event(diet) is None
        assert all(
            a["assertion_id"] != pref
            for a in await memory.l2.list_current_assertions(
                entity_id=f"user:{USER}",
                committed_only=False,
            )
        )
        assert (await memory.l1.get_user_visible_event(move))["content"] == MOVE
        forgotten = await probe(
            memory,
            shared_db,
            "withdrawn-after-restart",
            "我有什么忌口？",
            expected={},
            names=["香菜"],
            adapter=adapter,
        )
        assert not forgotten["implicit_terms"]
        assert all("香菜" not in statement for statement in forgotten["finding_text"])
        # These controls recovered their source evidence before this benchmark was added.
        for report in (diet_row, unique, ambiguous, old):
            assert report["originals_in_top_five"] == report["expected_originals"], report
        if adapter:
            incomplete = [
                report["scenario"]
                for report in (diet_row, unique, ambiguous, old, forgotten)
                if report.get("status", "completed") != "completed" or not report["answer"]
            ]
            assert not incomplete, f"Incomplete model responses: {incomplete}"
        assert unique["implicit_terms"] == ["林舟", "同事"]
        assert ambiguous["implicit_terms"] == ["林舟", "同事", "林川", "邻居"]
    finally:
        if adapter:
            await adapter._client.close()
        await memory.shutdown()


@pytest.mark.asyncio
async def test_shared_name_checks_ignore_prompt_capacity_and_stop_on_incomplete_scans(tmp_path, monkeypatch):
    from magi.memory.hybrid_retrieval.models import RetrievalQuery
    from magi.memory.person_references import check_person_references, resolve_person_references
    from magi.memory.unified_store import MemoryStoreTuning
    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use

    shared_db = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(shared_db)
    memory = build_memory_store(
        persist_dir=str(tmp_path / "memory"), memory_db_path=shared_db,
        l1_db_path=str(tmp_path / "l1.db"), enable_l3=False, enable_l4=False,
        tuning=MemoryStoreTuning(enable_l1_vectors=False, async_embeddings=False),
    )
    await memory.initialize(start_workers=False)
    try:
        catalog = memory.l2_entity_catalog

        async def introduce(i, name, alias):
            receipt = await project(
                memory, f"p{i}", f"我同事{name}，平时我叫他{alias}。{alias}的报价是{100+i}元。",
                1796817600 + i * 60,
            )
            ids = [receipt["event_id"]]
            person = await catalog.upsert_entity(
                entity_id=f"person:p{i}", canonical_name=name, entity_type="person", source_event_ids=ids,
            )
            await catalog.add_alias(entity_id=person, alias_text=alias, source_event_ids=ids)

        service = HybridRetrievalService(memory)
        use = UseContext.capture(
            owner_id=USER, sender_ref=USER, persona_id=None, purpose="lookup", visibility_scope=OWNER_PRIVATE,
        )
        await introduce(70, "王舟", "小王")
        for i, name in enumerate(("林清", "林川", "林南", "林江", "林天", "林东", "林风", "林城", "林书"), 1):
            await introduce(i, name, "老林")
            if i not in {1, 2, 8, 9}:
                continue
            with bind_use(use):
                for question in ("我上次说的老林的报价是多少？", "我上次说老林和小王的报价分别是多少？"):
                    req = RetrievalQuery(query=question, user_id=USER, for_finding_projection=True, query_mode="exact_fact")
                    prompt = await resolve_person_references(memory, req)
                    assert sum(len(g["candidates"]) for g in prompt) <= 8
                    assert all(len(g["candidates"]) == i for g in prompt if g["surface"] == "老林")
                    check = await check_person_references(memory, req, "exact_fact")
                    assert check.complete and len(check.ambiguous_introductions) == (i if i > 1 else 0)
                    payload = await service.query(req)
                    assert bool(payload.trace.get("ambiguous_person_reference")) is (i > 1)

        monkeypatch.setattr("magi.memory.person_references._MAX_SOURCE_ROWS", 3)
        with bind_use(use):
            result = await service.query(req)
            assert result.trace["person_check_incomplete"] and not result.l1_events
    finally:
        await memory.shutdown()

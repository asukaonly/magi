"""One fresh chat turn against the local fixture store, without an evidence prefetch."""

from __future__ import annotations

from magi.agent.task_agents.handlers.run_contracts import AgentRun
from magi.tools.registry_execution import ToolDispatch
import asyncio
import json
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import httpx

from _shared.user_projections import build_user_projection_repositories
from magi.agent.task_agents.handlers import (
    CapabilitySelection,
    ChatRuntimeContext,
    IncomingFactKind,
    TurnAdmissionDecision,
    UserMessagePayload,
)
from magi.bootstrap.tool_capabilities import build_tool_capabilities
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.context.service import _PromptPersonaMemory
from magi.control.common import InteractionBroker
from magi.control.permission import ControlSettings, PermissionGateway, PermissionRuleStore, RiskClassifier
from magi.llm.openai import OpenAIAdapter
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.unified_store import UnifiedMemoryStore
from magi.personality.loader import PersonalityConfig
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.tools.registry import ToolRegistry
from magi.core.tool_context import ToolExecutionContext
from magi_plugin_sdk.tools import ToolResult

_USER = "local_user"
_PRESET = Path(__file__).resolve().parents[3] / "personalities/zh/xiaoman.json"


def _elapsed(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


def owner_context(question: str) -> ChatRuntimeContext:
    """Build a fresh, typed owner message without any fixture answer metadata."""
    session = uuid4().hex
    return ChatRuntimeContext(
        agent_id=_USER, agent_type="chat", user_id=_USER, runtime_key=f"chat:{_USER}",
        session_id=session, active_run=AgentRun(session, f"run-{session}"), history_key=f"{_USER}::{session}",
        conversation_history=[], history=[], latest_fact=None, recent_facts=[], batch_facts=[],
        latest_user_message=question, incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
        latest_payload=UserMessagePayload(
            user_id=_USER, session_id=session, turn_id=uuid4().hex, content=question, source="magi-chat",
        ),
    )


def admission_flags(admission: TurnAdmissionDecision) -> dict[str, bool]:
    """Separate host policy from calls reaching the registered tool."""
    return {
        "allow_memory_lookup": admission.allow_memory_lookup,
        "explicit": bool(admission.initial_read and admission.initial_read.respond),
        "verify_personal_fact": bool(admission.initial_read and not admission.initial_read.respond),
    }


def chat_outcome(answer: str, outcome: dict[str, Any]) -> dict[str, Any]:
    """Keep the structured failure without replacing a missing user-visible answer."""
    return {
        "answer": answer, "status": outcome["status"],
        "error": outcome.get("failure_reason") or outcome.get("error_text"),
    }


def _observe(result: ToolResult, by_id: dict[str, str]) -> dict[str, Any]:
    data = result.data or {}
    recall = data.get("recall") or {}
    trace = (data.get("debug") or {}).get("retrieval_trace") or {}
    findings = [
        {"key": by_id.get(item.get("memory_ref")), "memory_ref": item.get("memory_ref"),
         "statement": item.get("statement")}
        for item in recall.get("findings", ())
    ]
    return {
        "ok": result.success, "error": result.error, "error_code": result.error_code,
        "findings": findings, "found": [row["key"] for row in findings if row["key"]],
        "answerability": recall.get("answerability"),
        "fact_guidance": (recall.get("answering_hints") or {}).get("fact_guidance"),
        "summary": recall.get("summary"), "answering_hints": recall.get("answering_hints"),
        "fact_limit": recall.get("fact_limit"),
        "reason": (recall.get("coverage") or {}).get("reason"),
        "grounding_filter": trace.get("grounding_filter"), "fact_verification": trace.get("fact_verification"),
    }


def observe_delivery(messages: list[dict[str, Any]], calls: list[dict[str, Any]]) -> None:
    """Record the final model-facing text, after product payload and token limits."""
    for message in messages:
        call_id = message.get("tool_call_id")
        if message.get("role") != "tool" or not call_id:
            continue
        call = next((row for row in calls if row["tool_call_id"] == call_id), None)
        if not call or "delivered" in call:
            continue
        content = message.get("content")
        if not isinstance(content, str):
            continue
        try:
            payload = json.loads(content)
        except ValueError:
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
            continue
        text = payload["data"].get("recall")
        if not isinstance(text, str):
            continue
        metadata = {}
        for line in text.splitlines():
            key, _, value = line.partition(": ")
            if key in {"answerability", "answering_hints"} and key not in metadata:
                try:
                    metadata[key] = json.loads(value)
                except ValueError:
                    continue
        call["delivered"] = {
            "text": text,
            "found": [
                item["key"] for item in call.get("findings", ()) if item["key"]
                and f'memory_ref={json.dumps(item["memory_ref"], ensure_ascii=False)}' in text
            ],
            "fact_guidance": (metadata.get("answering_hints") or {}).get("fact_guidance"),
            "answerability": metadata.get("answerability"),
        }


async def run_chat(
    *, memory: UnifiedMemoryStore, shared_db: str, service: HybridRetrievalService,
    adapter: OpenAIAdapter, question: str, by_id: dict[str, str], timeout: float,
) -> dict[str, Any]:
    """Capture only actual tool invocations made during the native chat loop."""
    calls: list[dict[str, Any]] = []
    requests: list[dict[str, Any]] = []
    flags: dict[str, bool] = {}

    async def observe_request(request: httpx.Request) -> None:
        if request.url.host not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Chat replay only supports local inference")
        if request.method == "POST":
            payload = json.loads(request.content)
            messages = payload.get("messages", [])
            system = "\n".join(str(msg.get("content")) for msg in messages if msg.get("role") == "system")
            requests.append({
                "reasoning_effort": payload.get("reasoning_effort"),
                "tools": [tool["function"]["name"] for tool in payload.get("tools") or []],
                "system_chars": len(system), "guidance_offset": system.find("# Memory Query Guidance"),
                "roles": [msg.get("role") for msg in messages],
                "user_text_present": any(
                    msg.get("role") == "user" and question in str(msg.get("content")) for msg in messages
                ),
                "tool_results": sum(msg.get("role") == "tool" for msg in messages),
            })
            observe_delivery(messages, calls)

    class ObservedRegistry(ToolRegistry):
        async def execute(self, dispatch: ToolDispatch, parameters: dict[str, Any], context: ToolExecutionContext) -> ToolResult:
            start = time.perf_counter()
            call = {
                "args": dict(parameters), "ok": False, "tool_call_id": context.env_vars.get("trace_tool_call_id"),
                "current_user_text_matches": context.env_vars.get("current_user_text") == question,
            }
            calls.append(call)
            try:
                result = await super().execute(dispatch, parameters, context)
                call.update(_observe(result, by_id))
                return result
            except (Exception, asyncio.CancelledError) as exc:
                call["error"] = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                call["elapsed_ms"] = _elapsed(start)

    async def turn() -> dict[str, Any]:
        config = PersonalityConfig.from_dict(json.loads(_PRESET.read_text(encoding="utf-8")))
        persona = _PromptPersonaMemory(persona_id="xiaoman", persona_name=config.name, config=config)
        registry = ObservedRegistry()
        registry.register(MemoryQueryTool)
        rules = PermissionRuleStore(db_path=None)
        await rules.initialize()
        gateway = PermissionGateway(
            classifier=RiskClassifier(), rules=rules, broker=InteractionBroker(), settings_provider=ControlSettings,
        )
        with patch("magi.chat.task_agent.runtime_execution_builder.tool_registry", registry):
            agent = ChatTaskAgent(
                agent_id=_USER, unified_memory=memory, hybrid_retrieval_service=service,
                llm_adapter=adapter, memory=persona,
                permission_gateway_provider=lambda: gateway,
                user_projection_repositories=build_user_projection_repositories(shared_db),
            )
        context = owner_context(question)
        async with agent.execution_scope(context):
            admission = await agent.admit_context(context)
            flags.update(admission_flags(admission))
            request = await agent.build_execution_request(
                context, admission, CapabilitySelection(tools=["memory_query"]),
            )
            with patch("magi.tools.capabilities._provider", return_value=build_tool_capabilities()):
                execution = await agent.execute_request(context, request)
            return chat_outcome(execution.response_text, execution.execution_outcome)

    hooks = adapter._client._client.event_hooks["request"]
    hooks.append(observe_request)
    start = time.perf_counter()
    try:
        row = await asyncio.wait_for(turn(), timeout=timeout)
    except Exception as exc:
        row = {"answer": None, "status": "error", "error": f"{type(exc).__name__}: {exc}"}
    finally:
        hooks.remove(observe_request)
    return {
        **row, "admission": flags, "registered_tool_invocations": len(calls),
        "calls": calls, "requests": requests, "elapsed_ms": _elapsed(start),
    }

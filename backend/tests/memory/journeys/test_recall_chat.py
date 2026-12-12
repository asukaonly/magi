"""Opt-in, loopback-only chat replay. Use one JSONL report per process."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import pytest

from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_memory_store
from _shared.user_projections import build_user_projection_repositories
from magi.agent.task_agents.handlers import UserMessagePayload
from magi.awareness.source_store import SourceStore
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.core.container import get_container
from magi.db import run_upgrade_head
from magi.i18n import language_context
from magi.llm.openai import OpenAIAdapter
from magi.llm.provider_bridge import LLMProviderBridge
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.plugins.projections import PluginProjectionService
from magi.plugins.sources import SourceRegistry
from magi.utils.runtime import get_runtime_paths
from recall_chat_runner import admission_flags, chat_outcome, observe_delivery, owner_context, run_chat
from test_passive_recall import configure_local_models, sync_sources
from test_recall_challenge import _DIGEST, _load

_REPORT = "MAGI_EVAL_CHAT_REPORT"
_ADMISSION = "owner_chat_v1"


def _select(questions: list[list[Any]], ids: str, shard: str) -> list[tuple[str, str]]:
    index, count = map(int, shard.split("/"))
    assert 0 <= index < count, "Use a zero-based shard such as 0/3"
    requested = {item.strip() for item in ids.split(",") if item.strip()}
    assert requested <= {q[0] for q in questions}, "Unknown question ID"
    selected = [(qid, text) for qid, _, text, _ in questions if not requested or qid in requested]
    return selected[index::count]


def _retry(row: dict[str, Any]) -> bool:
    return (
        row["status"] != "completed" or not (row["answer"] or "").strip()
        or bool(row.get("error"))
        or any(not call["ok"] or call.get("reason") == "local_retrieval_timeout" for call in row["calls"])
    )


def _pending(report: Path, config: dict[str, Any], selected: list[tuple[str, str]]) -> list[tuple[str, str]]:
    done = set()
    if report.exists():
        with report.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                assert row["config"] == config, "Report configuration changed. Choose a new output path."
                if not _retry(row):
                    done.add(row["qid"])
    return [pair for pair in selected if pair[0] not in done]


def _local_url(url: str) -> str:
    parsed = urlsplit(url)
    assert parsed.scheme in {"http", "https"} and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    assert not (parsed.username or parsed.password or parsed.query or parsed.fragment)
    return url


def _append(path: Path, row: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def test_chat_replay_shards_are_complete_and_do_not_pass_answers() -> None:
    _, questions = _load()
    shards = [_select(questions, "", f"{index}/3") for index in range(3)]
    assert sum(map(len, shards)) == 130
    assert {pair for shard in shards for pair in shard} == {(qid, text) for qid, _, text, _ in questions}
    assert _select(questions, "q2,q1", "0/1") == [(q[0], q[2]) for q in questions[:2]]
    with pytest.raises(AssertionError):
        _select(questions, "unknown", "0/1")
    with pytest.raises(AssertionError):
        _local_url("https://example.com/v1")


def test_chat_resume_skips_completed_no_lookup_but_retries_errors(tmp_path: Path) -> None:
    path = tmp_path / "chat.jsonl"
    selected = [("a", "First"), ("b", "Second"), ("c", "Third")]
    config = {"model": "local"}
    done = {"config": config, "status": "completed", "answer": "Unknown", "calls": []}
    _append(path, {**done, "qid": "a"})
    _append(path, {**done, "qid": "b", "calls": [{"ok": False}]})
    _append(path, {**done, "qid": "c", "status": "error", "answer": None})
    assert _pending(path, config, selected) == selected[1:]
    _append(path, {**done, "qid": "b", "calls": [{"ok": True, "reason": "local_retrieval_timeout"}]})
    assert _pending(path, config, selected) == selected[1:]
    _append(path, {**done, "qid": "b"})
    assert _pending(path, config, selected) == selected[2:]
    with pytest.raises(AssertionError):
        _pending(path, {"model": "other"}, selected)
    with pytest.raises(AssertionError, match="configuration changed"):
        _pending(path, {**config, "admission": _ADMISSION}, selected)


@pytest.mark.asyncio
@pytest.mark.usefixtures("bound_chat_reader")
async def test_replay_owner_admission_honors_lookup_and_refusal(tmp_path: Path) -> None:
    owner = owner_context("请查我的记录，我上次放在哪？")
    declined = owner_context("请不要查我的记录。")
    assert owner.session_id != declined.session_id
    assert isinstance(owner.latest_payload, UserMessagePayload)
    assert isinstance(declined.latest_payload, UserMessagePayload)
    assert owner.latest_payload.turn_id and owner.latest_payload.turn_id != declined.latest_payload.turn_id
    agent = ChatTaskAgent(
        agent_id=owner.user_id,
        user_projection_repositories=build_user_projection_repositories(str(tmp_path / "memory.db")),
    )
    explicit = await agent.admit_context(owner)
    assert explicit.required_memory_query == "我上次放在哪？"
    assert admission_flags(explicit)["explicit"]
    assert admission_flags(await agent.admit_context(declined)) == {
        "allow_memory_lookup": False, "explicit": False, "verify_personal_fact": False,
    }


def test_empty_failed_answer_preserves_the_agent_failure_reason() -> None:
    failed = chat_outcome("", {"status": "failed", "failure_reason": "missing response"})
    assert failed == {"status": "failed", "answer": "", "error": "missing response"}
    assert _retry(failed)
    assert chat_outcome("", {"status": "failed", "error_text": "transport timeout"})["error"] == "transport timeout"


def test_delivery_observer_excludes_omitted_originals() -> None:
    call = {"tool_call_id": "one", "findings": [
        {"key": "a", "memory_ref": "visible"}, {"key": "b", "memory_ref": "hidden"},
    ]}
    text = (
        '[Memory Recall]\ndelivery: {"omitted_memory_refs":["hidden"]}\nanswerability: "partial"\n'
        'answering_hints: {"fact_guidance":{"strategy":"clarify"}}\n- excerpt (memory_ref="visible")'
    )
    message = {"role": "tool", "tool_call_id": "one", "content": json.dumps({"data": {"recall": text}})}
    observe_delivery([message], [call])
    assert call["delivered"] == {
        "answerability": "partial", "text": text, "found": ["a"], "fact_guidance": {"strategy": "clarify"},
    }


@pytest.mark.asyncio
@pytest.mark.usefixtures("bound_chat_reader")
@pytest.mark.skipif(not os.getenv(_REPORT), reason="Set MAGI_EVAL_CHAT_REPORT for local model replay")
async def test_recall_chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    records, questions = _load()
    selected = _select(
        questions, os.getenv("MAGI_EVAL_CHAT_IDS", ""), os.getenv("MAGI_EVAL_CHAT_SHARD", "0/1"),
    )
    url = _local_url(os.environ["MAGI_EVAL_BASE_URL"])
    model = os.environ["MAGI_EVAL_MODEL"]
    timeout = float(os.getenv("MAGI_EVAL_CHAT_TIMEOUT", "180"))
    effort = os.getenv("MAGI_EVAL_VERIFIER_EFFORT", "")
    assert effort in {"", "none", "low", "medium", "high"}
    assert model and timeout > 0
    options, retrieval = configure_local_models(monkeypatch)
    retrieval = replace(
        retrieval, intent_decider_llm_enabled=False, grounding_filter_min_candidates=1,
        query_expansion_enabled=False, grounding_filter_timeout_seconds=30,
    )
    config = json.loads(json.dumps({
        "admission": _ADMISSION,
        "verifier_effort": effort, "fixture": _DIGEST, "model": model, "url": url, "timeout": timeout,
        "embedding": os.getenv("MAGI_EVAL_LOCAL_EMBEDDING_DIR"),
        "embedding_variant": os.getenv("MAGI_EVAL_EMBEDDING_VARIANT"),
        "reranker": os.getenv("MAGI_EVAL_LOCAL_RERANKER_DIR"), "retrieval": asdict(retrieval),
    }))
    report = Path(os.environ[_REPORT])
    pending = await asyncio.to_thread(_pending, report, config, selected)
    print(f"CHAT_REPLAY pending={len(pending)} selected={len(selected)}", flush=True)
    if not pending:
        return
    report.parent.mkdir(parents=True, exist_ok=True)
    previous = logging.root.manager.disable
    logging.disable(logging.INFO)
    try:
        run_upgrade_head(get_runtime_paths())
    finally:
        logging.disable(previous)
    path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(path)
    memory = build_memory_store(
        memory_db_path=path, l1_db_path=str(tmp_path / "l1.db"), persist_dir=str(tmp_path / "memory"), **options,
    )
    store = SourceStore(tmp_path / "sources.db")
    adapter = OpenAIAdapter(api_key="local", model=model, base_url=url)
    if effort:
        # Configure the local provider without changing the prompt or tool policy.
        completions = adapter._client.chat.completions
        create = completions.create

        async def configured_create(**kwargs: Any) -> Any:
            if not kwargs.get("tools") and kwargs.get("response_format", {}).get("type") == "json_object":
                kwargs["reasoning_effort"] = effort
            return await create(**kwargs)

        monkeypatch.setattr(completions, "create", configured_create)
    logging.disable(logging.INFO)
    errors = []
    try:
        await memory.initialize(start_projection_workers=False)
        ids = await sync_sources(tmp_path, memory, store, records)
        by_id = {event_id: key for key, event_id in ids.items()}
        assert len(by_id) == len(records) == 180
        if config["embedding"]:
            assert set(await memory.l1.get_event_vectors(list(by_id))) == set(by_id)
        service = HybridRetrievalService(memory, config=retrieval, llm_provider_bridge=LLMProviderBridge(adapter))
        with language_context("zh-CN"), get_container().override_providers(
            unified_memory=memory, hybrid_retrieval_service=service,
            runtime_bootstrap_context=SimpleNamespace(plugins=SimpleNamespace(source_store=store)),
            source_registry=SourceRegistry(), plugin_manager=SimpleNamespace(connection_store={}),
            plugin_projection_service=PluginProjectionService(iter_loaded_plugins=tuple),
        ):
            for qid, question in pending:
                result = await run_chat(
                    memory=memory, shared_db=path, service=service, adapter=adapter,
                    question=question, by_id=by_id, timeout=timeout,
                )
                row = {"qid": qid, "config": config, **result}
                await asyncio.to_thread(_append, report, row)
                if _retry(row):
                    errors.append(qid)
                print(
                    f"CHAT {qid} {row['status']} calls={row['registered_tool_invocations']} "
                    f"ms={row['elapsed_ms']} admission={row['admission']}",
                    flush=True,
                )
    finally:
        logging.disable(previous)
        await adapter._client.close()
        await memory.shutdown()
    assert not errors, f"Retry these incomplete turns using the same report: {errors}"

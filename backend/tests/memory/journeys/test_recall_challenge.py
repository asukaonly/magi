"""Replay the frozen multilingual challenge against the local memory_query tool."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import time
from collections import Counter
from pathlib import Path
from statistics import median
from types import SimpleNamespace
from typing import Any

import pytest

from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_memory_store
from _shared.capability_tools import invoke_tool
from magi.awareness.source_store import SourceStore
from magi.bootstrap.tool_capabilities import build_tool_capabilities
from magi.config.local_embedding_registry import get_local_embedding_registry
from magi.core.container import get_container
from magi.memory.answer_support import FactLimit
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.onnx_variants import resolve_variant_name
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use
from magi.plugins.projections import PluginProjectionService
from magi.plugins.sources import SourceRegistry
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.core.tool_context import ToolExecutionContext
from recall_measurement import StageCapture, evidence_counts
from test_passive_recall import FIXTURES, assert_source, configure_local_models, observations, sync_sources

_FIXTURE = FIXTURES / "recall_challenge.json"
_DIGEST = "7768946419a30f5f3dcf6df55e314d21118fc44da352a4b94c7308b0d674fe83"
_REPORT = "MAGI_EVAL_RECALL_REPORT"
_LIMIT = 5


def _load() -> tuple[list[tuple[str, str, int, str]], list[list[Any]]]:
    raw = _FIXTURE.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == _DIGEST, "Create a new benchmark version to change the frozen corpus"
    data = json.loads(raw)
    return list(observations(data["events"], data["noise"], repeats=12, day_step=3)), data["questions"]


def test_frozen_challenge_integrity() -> None:
    records, questions = _load()
    sources = {key: source for source, key, _, _ in records}
    assert len(records) == len(sources) == 180
    assert len({item[0] for item in questions}) == len({item[2] for item in questions}) == len(questions) == 130
    assert Counter(item[1] for item in questions) == {
        "browser": 20, "media": 15, "photos": 15, "calendar": 15, "git": 15, "multiple": 20,
        "missing": 10, "wrong_subject": 10, "unobserved": 5, "absent": 5,
    }
    assert Counter(len(item[3]) for item in questions) == {1: 80, 2: 20, 0: 30}
    for _, group, _, keys in questions:
        if group == "multiple":
            assert len({sources[key] for key in keys}) == 2
        elif keys:
            assert [sources[key] for key in keys] == [group]


def _counts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    positives = [row for row in rows if row["ranks"]]
    controls = [row for row in rows if not row["ranks"]]

    def complete(row: dict[str, Any], stage: str, limit: int) -> bool:
        return all(item[stage] is not None and item[stage] <= limit for item in row["ranks"].values())

    return {
        "questions": len(positives),
        "single": sum(len(row["ranks"]) == 1 for row in positives),
        "single_top1": sum(len(row["ranks"]) == 1 and complete(row, "tool", 1) for row in positives),
        "top5": sum(complete(row, "tool", _LIMIT) for row in positives),
        "stages": {
            stage: {f"top{k}": sum(complete(row, stage, k) for row in positives) for k in (1, 5, 20)}
            for stage in StageCapture.stages
        },
        "retrieved_and_sufficient": sum(
            complete(row, "tool", _LIMIT) and row["sufficient"] for row in positives
        ),
        "missed_but_sufficient": sum(
            not complete(row, "tool", _LIMIT) and row["sufficient"] for row in positives
        ),
        "controls": len(controls),
        "controls_not_sufficient": sum(not row["sufficient"] for row in controls),
    }


def test_scores_require_every_original_and_separate_nonanswers() -> None:
    def record(position: int | None) -> dict[str, int | None]:
        return dict.fromkeys((*StageCapture.stages, "tool"), position)

    score = _counts([
        {"ranks": {"one": record(1)}, "sufficient": False},
        {"ranks": {"two": record(1), "three": record(None)}, "sufficient": True},
        {"ranks": {"four": record(2), "five": record(5)}, "sufficient": True},
        {"ranks": {}, "sufficient": False},
        {"ranks": {}, "sufficient": True},
    ])
    assert score["single"] == score["single_top1"] == 1
    assert score["questions"] == 3
    assert score["top5"] == score["stages"]["rrf"]["top5"] == 2
    assert score["retrieved_and_sufficient"] == score["missed_but_sufficient"] == 1
    assert score["controls"] == 2 and score["controls_not_sufficient"] == 1


def test_support_is_attributed_to_the_original_that_passed() -> None:
    counts = evidence_counts([
        {"ranks": {"a": {}}, "support": {"a": "conditional", "b": "direct"}, "sufficient": True},
        {"ranks": {"c": {}, "d": {}}, "support": {"c": "direct"}, "sufficient": True},
        {"ranks": {"e": {}}, "support": {"f": "unassessed"}, "sufficient": True},
        {"ranks": {"g": {}}, "support": {"g": "direct"}, "sufficient": True},
        {"ranks": {"h": {}}, "support": {"h": "contextual"}, "sufficient": False, "reason": "missing_field"},
        {"ranks": {}, "support": {"i": "direct"}, "sufficient": True},
        {"ranks": {}, "support": {}, "sufficient": False, "reason": None},
        {"ranks": {"j": {}}, "support": {"j": "contextual"}, "sufficient": False,
         "answerability": "unreviewed", "fact_limit": FactLimit.UNREVIEWED, "reason": None},
        {"ranks": {}, "support": {}, "sufficient": False, "fact_limit": FactLimit.ATTRIBUTE, "reason": "timeout"},
    ])
    assert counts == {
        "target_levels": {"direct": 2, "conditional": 1, "contextual": 2, "insufficient": 0,
                          "unassessed": 0, "missing": 2},
        "non_target_levels": {"direct": 2, "unassessed": 1},
        "unreviewed_pages": 1, "fact_limits": {FactLimit.ATTRIBUTE.value: 1, FactLimit.UNREVIEWED.value: 1},
        "coverage_reasons": {"missing_field": 1, "timeout": 1},
        "sufficient_no_target_visible": 1, "sufficient_only_non_target_direct": 1,
        "sufficient_all_targets_direct": 1, "controls_sufficient": 1,
    }


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv(_REPORT), reason="Set MAGI_EVAL_RECALL_REPORT to run the full local challenge")
async def test_recall_challenge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    records, questions = _load()
    originals = {key: (source, body) for source, key, _, body in records}
    path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(path)
    options, config = configure_local_models(monkeypatch)
    embedding_dir = os.getenv("MAGI_EVAL_LOCAL_EMBEDDING_DIR")
    memory = build_memory_store(
        memory_db_path=path, l1_db_path=str(tmp_path / "l1.db"), persist_dir=str(tmp_path / "memory"), **options,
    )
    store = SourceStore(tmp_path / "sources.db")
    context = ToolExecutionContext(
        agent_id="journey", env_vars={"user_id": "local_user"}, capabilities=build_tool_capabilities(),
    )
    probe = StageCapture()
    probe.install(monkeypatch)
    rows = []
    try:
        # Source commits enqueue durable L2 work, but this replay has no extraction model.
        await memory.initialize(start_projection_workers=False)
        start = time.perf_counter()
        ids = await sync_sources(tmp_path, memory, store, records)
        ingest_seconds = time.perf_counter() - start
        by_id = {event_id: key for key, event_id in ids.items()}
        assert ids.keys() == originals.keys() and len(by_id) == len(records)
        if embedding_dir:
            assert set(await memory.l1.get_event_vectors(list(by_id))) == set(by_id)
        with get_container().override_providers(
            unified_memory=memory,
            hybrid_retrieval_service=HybridRetrievalService(memory, config=config),
            runtime_bootstrap_context=SimpleNamespace(plugins=SimpleNamespace(source_store=store)),
            source_registry=SourceRegistry(),
            plugin_manager=SimpleNamespace(connection_store={}),
            plugin_projection_service=PluginProjectionService(iter_loaded_plugins=tuple),
        ):
            for qid, group, question, gold in questions:
                probe.clear()
                start = time.perf_counter()
                # The challenge enters at the tool, after chat normally binds the owner turn.
                with bind_use(UseContext.capture(
                    owner_id="local_user", sender_ref="local_user", persona_id=None, purpose="chat",
                    visibility_scope=OWNER_PRIVATE, explicit_lookup=True,
                )):
                    result = await invoke_tool(MemoryQueryTool(), {"query": question, "limit": _LIMIT}, context)
                elapsed = (time.perf_counter() - start) * 1000
                assert result.success, (qid, result.error)
                recall = result.data["recall"]
                found = []
                for finding in recall["findings"]:
                    ref = finding["memory_ref"]
                    key = by_id[ref]
                    source, text = originals[key]
                    assert_source(finding, source, key, ref, text)
                    found.append(key)
                assert len(found) <= _LIMIT
                assert recall["answerability"] in {"sufficient", "partial", "insufficient", "unreviewed"}
                if recall["answerability"] == "unreviewed":
                    assert found and recall["fact_limit"] == FactLimit.UNREVIEWED
                ranks = {
                    key: {**probe.ranks(ids[key]), "tool": found.index(key) + 1 if key in found else None}
                    for key in gold
                }
                rows.append({
                    "id": qid, "group": group, "language": "en" if question[0].isascii() else "zh",
                    "ranks": ranks, "counts": probe.counts(), "found": found,
                    "support": {key: probe.support(ids[key]) for key in found},
                    "answerability": recall["answerability"], "fact_limit": recall.get("fact_limit"),
                    "reason": recall.get("coverage", {}).get("reason"),
                    "sufficient": recall["answerability"] == "sufficient", "elapsed_ms": round(elapsed, 2),
                })
    finally:
        await memory.shutdown()

    warm = sorted(row["elapsed_ms"] for row in rows[1:])
    summary = _counts(rows)
    groups = {
        value: [row for row in rows if row[field] == value]
        for field in ("group", "language") for value in sorted({row[field] for row in rows})
    }
    model = Path(embedding_dir).name if embedding_dir else None
    report = {
        "fixture_sha256": _DIGEST, "records": len(records),
        "embedding": model,
        "embedding_variant": resolve_variant_name(
            get_local_embedding_registry().get(model), override=os.getenv("MAGI_EVAL_EMBEDDING_VARIANT")
        ) if model else None,
        "reranker": config.cross_encoder_model_id, "reranker_variant": config.cross_encoder_variant,
        "ingest_seconds": round(ingest_seconds, 2), "first_ms": rows[0]["elapsed_ms"],
        "warm_p50_ms": median(warm), "warm_p95_ms": warm[math.ceil(0.95 * len(warm)) - 1],
        "summary": summary,
        "breakdown": {name: _counts(group) for name, group in groups.items()},
        "evidence": evidence_counts(rows),
        "evidence_breakdown": {name: evidence_counts(group) for name, group in groups.items()},
        "rows": rows,
    }
    await asyncio.to_thread(Path(os.environ[_REPORT]).write_text, json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("RECALL_CHALLENGE", json.dumps(summary))
    print("RECALL_EVIDENCE", json.dumps(report["evidence"]))
    if embedding_dir:
        assert all(row["counts"]["vector"] for row in rows)
    assert summary["stages"]["rerank"]["top20"] > 0
    if os.getenv("MAGI_EVAL_REQUIRE_TARGETS") == "1":
        assert summary["stages"]["rerank"]["top20"] >= 95, summary
        assert summary["top5"] >= 90, summary
        assert summary["single_top1"] >= 60, summary
        assert summary["controls_not_sufficient"] >= 29, summary

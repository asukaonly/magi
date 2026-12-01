import json
import sqlite3

import pytest

from benchmark.common.io import read_jsonl, write_jsonl
from benchmark.longmemeval.adapter import dataset_row_sha256
from benchmark.longmemeval.compare_answers import prepare, score


@pytest.fixture
def runs(tmp_path):
    ref = {
        "question_id": "opaque-id", "question_type": "preference", "question": "What did I order?",
        "answer": "The mint tea", "haystack_session_ids": ["old", "new"], "answer_session_ids": ["old"],
        "haystack_sessions": [[{"has_answer": True}, {"has_answer": True}], [{}]],
    }
    dataset = tmp_path / "dataset.json"
    dataset.write_text(json.dumps([ref]))
    row = {
        "question_id": ref["question_id"], "dataset_row_sha256": dataset_row_sha256(ref),
        "trace": {}, "answer_trace": {"answer_source": "llm", "model": "model",
                                      "system_prompt_sha256": "a" * 64, "l3_reflection_count": 0},
        "model_answer": "Mint tea",
        "requested_top_k": 5, "query_mode": "auto", "retrieved_turn_ids": ["new:turn-1", "old:turn-1"],
        "query_attempts": 1, "query_elapsed_seconds": 1.25, "request_start_epoch": 100,
        "request_end_epoch": 101,
    }
    baseline = write_jsonl(tmp_path / "baseline.jsonl", [row])
    candidate = write_jsonl(tmp_path / "candidate.jsonl", [row | {
        "model_answer": "Tea with mint", "retrieved_turn_ids": ["old:turn-1", "old:turn-1", "old:turn-2"]
    }])
    return dataset, baseline, candidate, tmp_path / "review"


def test_reviews_are_blinded_and_evidence_is_scored_separately(runs):
    dataset, baseline, candidate, out = runs
    prepare(dataset, baseline, candidate, out)
    items = read_jsonl(out / "review.jsonl")
    assert len({row["blind_id"] for row in items}) == 2
    for item in items:
        assert set(item) == {"blind_id", "question", "reference_answer", "model_answer", "correct"}
        item["correct"] = item["model_answer"] == "Mint tea"
    write_jsonl(out / "review.jsonl", reversed(items))
    results = score(out / "review.jsonl", out / "key.json")
    assert results["baseline"]["correct_answers"] == 1
    assert results["candidate"]["correct_answers"] == 0
    assert results["baseline"]["any_annotated_turn_at_5"] == 1
    assert results["baseline"]["all_annotated_turns_at_5"] == 0
    assert results["candidate"]["all_annotated_turns_at_5"] == 1
    assert results["baseline"]["p95_seconds"] == 1.25
    assert results["baseline"]["usage"] is None
    items[0]["model_answer"] = "Changed after blinding"
    write_jsonl(out / "review.jsonl", items)
    with pytest.raises(ValueError, match="changed"):
        score(out / "review.jsonl", out / "key.json")


@pytest.mark.parametrize("changes", [
    {"model_answer": None, "hypothesis": "fallback evidence"},
    {"trace": {"skipped": True}},
    {"dataset_row_sha256": "another corpus"},
    {"requested_top_k": 10},
    {"query_mode": "l1_only"},
    {"answer_trace": {"answer_source": "llm", "model": "other",
                      "system_prompt_sha256": "a" * 64, "l3_reflection_count": 1}},
])
def test_incomparable_or_unmeasured_answers_cannot_enter_review(runs, changes):
    dataset, baseline, candidate, out = runs
    write_jsonl(candidate, [read_jsonl(candidate)[0] | changes])
    with pytest.raises(ValueError):
        prepare(dataset, baseline, candidate, out)


@pytest.mark.parametrize("per_question", [False, True])
def test_only_query_calls_count_and_missing_usage_is_visible(runs, tmp_path, per_question):
    dataset, baseline, candidate, out = runs
    usage = tmp_path / "baselines" if per_question else tmp_path / "usage.db"
    db_path = usage / "opaque-id/data/runtime/llm_usage.db" if per_question else usage
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as db:
        db.execute("""CREATE TABLE llm_usage (
            agent_id TEXT, request_kind TEXT, provider TEXT, model TEXT, usage_available INTEGER,
            success INTEGER, prompt_tokens INTEGER, completion_tokens INTEGER, created_at REAL)""")
        db.executemany("INSERT INTO llm_usage VALUES (?,?,?,?,?,?,?,?,?)", [
            ("memory_eval", "eval:memory_answering", "local", "model", 1, 1, 50, 11, 100.5),
            ("memory:hybrid_retrieval", "query", "local", "aux", 0, 0, 0, 0, 100.4),
            ("background", "maintenance", "local", "aux", 1, 1, 500, 20, 100.6),
            ("memory_eval", "eval:memory_answering", "local", "model", 1, 1, 75, 21, 99.9),
        ])
    prepare(dataset, baseline, candidate, out, usage, usage)
    items = read_jsonl(out / "review.jsonl")
    with pytest.raises(ValueError, match="boolean grade"):
        score(out / "review.jsonl", out / "key.json")
    write_jsonl(out / "review.jsonl", [row | {"correct": True} for row in items])
    summary = score(out / "review.jsonl", out / "key.json")["baseline"]["usage"]
    assert summary == {
        "calls": 2, "calls_with_usage": 1, "failed_calls": 1, "measured_prompt_tokens": 50,
        "measured_completion_tokens": 11, "answer_models": ["local/model"],
    }

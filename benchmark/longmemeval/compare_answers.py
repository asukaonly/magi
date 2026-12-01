"""Prepare and score a blinded comparison of two top-five LongMemEval QA runs."""

from __future__ import annotations

import argparse
import json
import math
import secrets
import sqlite3
import statistics
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from benchmark.common.io import read_jsonl, write_jsonl
from benchmark.longmemeval.adapter import dataset_row_sha256


def _index(rows: Iterable[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    result = {}
    for row in rows:
        value = row[key]
        if not isinstance(value, str) or not value or value in result:
            raise ValueError(f"Missing or duplicate {key}")
        result[value] = row
    if not result:
        raise ValueError("Empty evaluation input")
    return result


def _evidence_hits(ref: dict[str, Any], result: dict[str, Any]) -> dict[str, bool]:
    originals = {
        f"{session_id}:turn-{index}"
        for session_id, turns in zip(ref["haystack_session_ids"], ref["haystack_sessions"], strict=True)
        for index, turn in enumerate(turns, 1)
        if turn.get("has_answer")
    }
    if not originals:
        raise ValueError(f"No annotated original turns for {ref['question_id']}")
    turns = list(dict.fromkeys(result["retrieved_turn_ids"]))[:5]
    sessions = [turn.rsplit(":turn-", 1)[0] for turn in turns]
    expected_sessions = set(ref["answer_session_ids"])
    return {
        "answer_session_at_1": bool(expected_sessions.intersection(sessions[:1])),
        "answer_session_at_5": bool(expected_sessions.intersection(sessions)),
        "any_annotated_turn_at_5": bool(originals.intersection(turns)),
        "all_annotated_turns_at_5": originals.issubset(turns),
    }


def _query_usage(db_path: Path, result: dict[str, Any]) -> list[dict[str, Any]]:
    # Each arm must use an isolated service with no other queries during this interval.
    if db_path.is_dir():
        question_id = result["question_id"]
        if not question_id or Path(question_id).name != question_id or question_id == "..":
            raise ValueError("Question ID must name one service directory")
        db_path = db_path / question_id / "data" / "runtime" / "llm_usage.db"
    with sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        records = db.execute(
            """SELECT request_kind, provider, model, usage_available, success,
                      prompt_tokens, completion_tokens
               FROM llm_usage
               WHERE created_at >= ? AND created_at <= ?
                 AND (agent_id = 'memory:hybrid_retrieval' OR request_kind = 'eval:memory_answering')""",
            (result["request_start_epoch"], result["request_end_epoch"]),
        ).fetchall()
    answer_models = [r for r in records if r["request_kind"] == "eval:memory_answering" and r["success"]]
    if len(answer_models) != 1:
        raise ValueError("Expected one successful answering call per question in the isolated usage database")
    return [dict(record) for record in records]


def prepare(dataset: Path, baseline: Path, candidate: Path, out: Path,
            baseline_usage: Path | None = None, candidate_usage: Path | None = None) -> None:
    if bool(baseline_usage) != bool(candidate_usage):
        raise ValueError("Supply both isolated usage databases or omit both")
    refs = _index(json.loads(dataset.read_text(encoding="utf-8")), "question_id")
    review = []
    mapping = {}
    settings = set()
    answer_settings = set()
    models = set()
    for arm, trace, db_path in (("baseline", baseline, baseline_usage), ("candidate", candidate, candidate_usage)):
        predictions = _index(read_jsonl(trace), "question_id")
        if refs.keys() != predictions.keys():
            raise ValueError(f"{arm} trace and dataset have different questions")
        for qid, ref in refs.items():
            result = predictions[qid]
            if result["dataset_row_sha256"] != dataset_row_sha256(ref):
                raise ValueError(f"{arm} dataset fingerprint mismatch for {qid}")
            if result["requested_top_k"] != 5:
                raise ValueError(f"{arm} did not request five results for {qid}")
            settings.add(result["query_mode"])
            answer = result["model_answer"]
            if (result["trace"].get("skipped") or result["answer_trace"].get("answer_source") != "llm"
                    or not isinstance(answer, str) or not answer.strip()):
                raise ValueError(f"{arm} missing measured model answer for {qid}")
            trace_model = result["answer_trace"]["model"]
            system_prompt = result["answer_trace"]["system_prompt_sha256"]
            if not trace_model or not system_prompt:
                raise ValueError(f"{arm} missing answering model or prompt identity for {qid}")
            answer_settings.add((trace_model, system_prompt))
            elapsed = result["query_elapsed_seconds"]
            if not math.isfinite(elapsed) or elapsed < 0:
                raise ValueError(f"Invalid query duration for {qid}")
            usage = _query_usage(db_path, result) if db_path is not None else None
            for record in usage or []:
                if record["request_kind"] == "eval:memory_answering" and record["success"]:
                    models.add((record["provider"], record["model"]))
            blind_id = secrets.token_hex(12)
            item = {
                "blind_id": blind_id, "question": ref["question"],
                "reference_answer": ref["answer"], "model_answer": answer,
            }
            review.append({**item, "correct": None})
            mapping[blind_id] = {
                "arm": arm, "question_id": qid, "question_type": ref["question_type"],
                "review_sha256": dataset_row_sha256(item), "evidence": _evidence_hits(ref, result),
                "l3_reflection_count": result["answer_trace"]["l3_reflection_count"],
                "query_elapsed_seconds": elapsed, "query_attempts": result["query_attempts"], "usage": usage,
            }
    if len(settings) != 1 or len(answer_settings) != 1 or len(models) > 1:
        raise ValueError("Paired runs require the same retrieval mode, answering model and system prompt")
    secrets.SystemRandom().shuffle(review)
    out.mkdir(parents=True, exist_ok=False)
    write_jsonl(out / "review.jsonl", review)
    (out / "key.json").write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    latencies = sorted(row["query_elapsed_seconds"] for row in rows)
    summary = {
        "questions": len(rows),
        "correct_answers": sum(row["correct"] for row in rows),
        "query_attempts": sum(row["query_attempts"] for row in rows),
        "answers_receiving_l3": sum(row["l3_reflection_count"] > 0 for row in rows),
        "median_seconds": statistics.median(latencies),
        "p95_seconds": latencies[math.ceil(0.95 * len(rows)) - 1],
        **{name: sum(row["evidence"][name] for row in rows) for name in rows[0]["evidence"]},
        "usage": None,
    }
    if all(row["usage"] is not None for row in rows):
        calls = [record for row in rows for record in row["usage"]]
        measured = [record for record in calls if record["usage_available"]]
        summary["usage"] = {
            "calls": len(calls), "calls_with_usage": len(measured),
            "failed_calls": sum(not record["success"] for record in calls),
            "measured_prompt_tokens": sum(record["prompt_tokens"] for record in measured),
            "measured_completion_tokens": sum(record["completion_tokens"] for record in measured),
            "answer_models": sorted({f"{r['provider']}/{r['model']}" for r in calls
                                     if r["request_kind"] == "eval:memory_answering" and r["success"]}),
        }
    return summary


def score(review_path: Path, key_path: Path) -> dict[str, Any]:
    mapping = json.loads(key_path.read_text(encoding="utf-8"))
    review = _index(read_jsonl(review_path), "blind_id")
    if review.keys() != mapping.keys():
        raise ValueError("Missing or unmatched graded answers")
    for blind_id, item in review.items():
        correct = item.pop("correct")
        if type(correct) is not bool:
            raise ValueError(f"Missing boolean grade for {blind_id}")
        if dataset_row_sha256(item) != mapping[blind_id]["review_sha256"]:
            raise ValueError(f"Review content changed for {blind_id}")
        mapping[blind_id]["correct"] = correct
    report = {}
    for arm in ("baseline", "candidate"):
        rows = [row for row in mapping.values() if row["arm"] == arm]
        report[arm] = {
            **_summarize(rows),
            "by_type": {name: _summarize([row for row in rows if row["question_type"] == name])
                        for name in sorted({row["question_type"] for row in rows})},
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    verbs = parser.add_subparsers(dest="action", required=True)
    prepare_args = verbs.add_parser("prepare", help="Create a shuffled review sheet and a private answer key")
    for name in ("dataset", "baseline", "candidate", "out"):
        prepare_args.add_argument(f"--{name}", type=Path, required=True)
    for name in ("baseline-usage", "candidate-usage"):
        prepare_args.add_argument(f"--{name}", type=Path)
    score_args = verbs.add_parser("score", help="Score a completed review sheet against its key")
    score_args.add_argument("--review", type=Path, required=True)
    score_args.add_argument("--key", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.dataset, args.baseline, args.candidate, args.out, args.baseline_usage, args.candidate_usage)
    else:
        print(json.dumps(score(args.review, args.key), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

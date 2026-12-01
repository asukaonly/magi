"""Query previously replayed LongMemEval namespaces and export predictions."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
for candidate in (REPO_ROOT, BACKEND_SRC):
    candidate_text = str(candidate)
    if candidate_text not in sys.path:
        sys.path.insert(0, candidate_text)

from magi.memory.eval_support.contracts import EvalMemoryQueryResult

from benchmark.common.io import write_jsonl
from benchmark.common.paths import build_run_output_dir, resolve_backend_url
from benchmark.longmemeval.adapter import (
    adapt_longmemeval_entry,
    dataset_row_sha256,
    longmemeval_namespace,
)
from benchmark.longmemeval.backend_client import BackendEvalService
from benchmark.longmemeval.report import (
    compute_session_recall_summary,
    export_official_predictions,
)
from benchmark.longmemeval.runner import (
    load_longmemeval_rows,
    synthesize_hypothesis_from_hits,
)

MAX_QUERY_RETRIES = 3
ERROR_HYPOTHESIS = "__error__"


class SupportsQueryService(Protocol):
    """Small protocol for query-only memory retrieval."""

    async def query_memory(self, query: Any) -> Any:
        """Execute a memory-only retrieval query."""


@dataclass(slots=True)
class LongMemEvalQueryArtifacts:
    """Files produced by a query-only invocation."""

    output_dir: Path
    predictions_path: Path
    predictions_with_trace_path: Path
    summary_path: Path


@dataclass(slots=True)
class QueryProgress:
    """Progress snapshot for memory query evaluation."""

    question_index: int
    total_questions: int
    question_id: str
    namespace: str
    hit_count: int
    total_hit_count: int


async def query_longmemeval_rows(
    *,
    rows: Sequence[dict[str, Any]],
    eval_service: SupportsQueryService,
    run_id: str,
    output_root: str | Path,
    benchmark_name: str = "longmemeval",
    progress_reporter: Callable[[QueryProgress], None] | None = None,
    answer_with_llm: bool = False,
    mode: str = "auto",
    top_k: int | None = None,
) -> LongMemEvalQueryArtifacts:
    if top_k is not None and not 1 <= top_k <= 200:
        raise ValueError("top_k must be between 1 and 200")
    output_dir = build_run_output_dir(
        root_dir=output_root,
        benchmark_name=benchmark_name,
        run_id=run_id,
    )

    traced_predictions: list[dict[str, Any]] = []
    total_hit_count = 0
    total_questions = len(rows)
    for question_index, row in enumerate(rows, start=1):
        question_id = str(row.get("question_id") or "")
        namespace = longmemeval_namespace(
            benchmark_name=benchmark_name,
            run_id=run_id,
            question_id=question_id,
        )
        adapted = adapt_longmemeval_entry(row, namespace=namespace)
        query_obj = replace(adapted.query, mode=mode, answer_with_llm=answer_with_llm)
        if top_k is not None:
            query_obj = replace(query_obj, top_k=top_k)
        query_result: EvalMemoryQueryResult | None = None
        last_error: str | None = None
        request_start_epoch = time.time()
        started_at = time.perf_counter()
        for attempt in range(1, MAX_QUERY_RETRIES + 1):
            try:
                query_result = await eval_service.query_memory(query_obj)
                break
            except Exception as exc:  # noqa: BLE001 - record failed questions and continue the run
                last_error = f"{type(exc).__name__}: {exc}"
                print(
                    f"[Query retry] question_id={question_id} attempt={attempt}/{MAX_QUERY_RETRIES} error={last_error}",
                    flush=True,
                )
                if attempt < MAX_QUERY_RETRIES:
                    await asyncio.sleep(1.0 * attempt)

        elapsed = time.perf_counter() - started_at
        request_end_epoch = time.time()
        if query_result is None:
            print(
                f"[Query skipped] question_id={question_id} all {MAX_QUERY_RETRIES} attempts failed, marking as {ERROR_HYPOTHESIS}",
                flush=True,
            )
            query_result = EvalMemoryQueryResult(
                hits=[],
                trace={"error": last_error, "skipped": True},
            )

        hit_count = len(query_result.hits)
        total_hit_count += hit_count

        # Retrieval compression metrics
        haystack_total_chars = sum(
            len(str(turn.get("content") or ""))
            for session_turns in (row.get("haystack_sessions") or [])
            for turn in (session_turns or [])
        )
        retrieved_chars = sum(
            len(str(getattr(hit, "content", "") or ""))
            for hit in query_result.hits
        )
        retrieval_ratio = (retrieved_chars / haystack_total_chars) if haystack_total_chars > 0 else 0.0

        if progress_reporter is not None:
            progress_reporter(
                QueryProgress(
                    question_index=question_index,
                    total_questions=total_questions,
                    question_id=adapted.question_id,
                    namespace=namespace,
                    hit_count=hit_count,
                    total_hit_count=total_hit_count,
                )
            )
        skipped = query_result.trace.get("skipped", False)
        if skipped:
            hypothesis = ERROR_HYPOTHESIS
        else:
            hypothesis = query_result.answer or synthesize_hypothesis_from_hits(hits=query_result.hits)
        traced_predictions.append(
            {
                "question_id": adapted.question_id,
                "question_type": adapted.question_type,
                "expected_answer": adapted.expected_answer,
                "answer_session_ids": adapted.answer_session_ids,
                "namespace": namespace,
                "hypothesis": hypothesis,
                "model_answer": query_result.answer,
                "query_elapsed_seconds": elapsed,
                "request_start_epoch": request_start_epoch,
                "request_end_epoch": request_end_epoch,
                "query_attempts": attempt,
                "requested_top_k": query_obj.top_k,
                "query_mode": query_obj.mode,
                "dataset_row_sha256": dataset_row_sha256(row),
                "haystack_total_chars": haystack_total_chars,
                "retrieved_chars": retrieved_chars,
                "retrieval_ratio": round(retrieval_ratio, 4),
                **adapted.scoring_ids(query_result.retrieved_session_ids, query_result.retrieved_turn_ids),
                "retrieved_event_ids": query_result.retrieved_event_ids,
                "trace": query_result.trace,
                "answer_trace": query_result.answer_trace,
                "metadata": adapted.metadata,
            }
        )

    predictions_with_trace_path = write_jsonl(
        output_dir / "predictions_with_trace.jsonl",
        traced_predictions,
    )
    predictions_path = export_official_predictions(output_dir / "predictions.jsonl", traced_predictions)
    summary = compute_session_recall_summary(traced_predictions, k=1)

    # Aggregate retrieval compression stats
    ratios = [p["retrieval_ratio"] for p in traced_predictions if p.get("haystack_total_chars", 0) > 0]
    if ratios:
        summary["retrieval_compression"] = {
            "mean_ratio": round(sum(ratios) / len(ratios), 4),
            "median_ratio": round(sorted(ratios)[len(ratios) // 2], 4),
            "min_ratio": round(min(ratios), 4),
            "max_ratio": round(max(ratios), 4),
            "zero_retrieval_count": sum(1 for r in ratios if r == 0.0),
            "questions_measured": len(ratios),
        }

    summary_path = output_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return LongMemEvalQueryArtifacts(
        output_dir=output_dir,
        predictions_path=predictions_path,
        predictions_with_trace_path=predictions_with_trace_path,
        summary_path=summary_path,
    )


def print_query_progress(progress: QueryProgress) -> None:
    """Print per-question memory query progress to stdout."""
    print(
        "[Query replay] "
        f"{progress.question_index}/{progress.total_questions} "
        f"question_id={progress.question_id} "
        f"hits={progress.hit_count} "
        f"total_hits={progress.total_hit_count}"
    )


async def _run_cli(args: argparse.Namespace) -> LongMemEvalQueryArtifacts:
    rows = load_longmemeval_rows(args.dataset, limit=args.limit)
    backend_url = args.backend_url or resolve_backend_url()
    return await query_longmemeval_rows(
        rows=rows,
        eval_service=BackendEvalService(backend_url),
        run_id=args.run_id,
        output_root=args.output_root,
        progress_reporter=print_query_progress,
        answer_with_llm=args.answer_with_llm,
        mode=args.mode,
        top_k=args.top_k,
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Query previously replayed LongMemEval memory.")
    parser.add_argument("--dataset", required=True, help="Path to a LongMemEval JSON dataset file.")
    parser.add_argument("--output-root", default="benchmark/outputs", help="Directory for benchmark outputs.")
    parser.add_argument("--run-id", default="smoke", help="Logical run identifier.")
    parser.add_argument("--limit", type=int, default=None, help="Optional sample limit for quick runs.")
    parser.add_argument("--top-k", type=int, help="Number of hits to request per question (1 to 200).")
    parser.add_argument("--backend-url", default=None, help="Optional Magi backend base URL for full-memory eval.")
    parser.add_argument(
        "--answer-with-llm",
        action="store_true",
        help="Use the backend LLM to synthesize a final answer from retrieved hits.",
    )
    parser.add_argument(
        "--mode",
        default="auto",
        help="Memory retrieval mode hint (auto|detail|summary|experience|graph|strategy|l1_only).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    artifacts = asyncio.run(_run_cli(args))
    print(f"Wrote {artifacts.predictions_path}")
    print(f"Wrote {artifacts.predictions_with_trace_path}")
    print(f"Wrote {artifacts.summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Grade an anonymized compare_answers review with the upstream LongMemEval judge."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from benchmark.common.io import read_jsonl, write_jsonl
from benchmark.longmemeval.evaluate_official import build_predictions_path, run_official_evaluation


def grade_review(
    *,
    review: Path,
    dataset: Path,
    evaluator: Path,
    output: Path,
    judge: str,
    python: str,
) -> None:
    """Give the evaluator only opaque IDs, questions, answers and scoring rubrics."""
    rows = read_jsonl(review)
    references = json.loads(dataset.read_text(encoding="utf-8"))
    by_question = {row["question"]: row for row in references}
    if len(by_question) != len(references):
        raise ValueError("Question text must identify a unique rubric")
    if not rows or len({row["blind_id"] for row in rows}) != len(rows):
        raise ValueError("Empty review or duplicate blind IDs")
    hypotheses, rubrics = [], []
    for item in rows:
        ref = by_question[item["question"]]
        if ref["answer"] != item["reference_answer"]:
            raise ValueError("Blinded reference answer differs from the dataset")
        blind_id = item["blind_id"]
        # The upstream judge derives the abstention rubric from the ID suffix.
        if "_abs" in ref["question_id"]:
            blind_id += "_abs"
        hypotheses.append({"question_id": blind_id, "hypothesis": item["model_answer"]})
        rubrics.append(
            {
                "question_id": blind_id,
                "question_type": ref["question_type"],
                "question": ref["question"],
                "answer": ref["answer"],
            }
        )
    with TemporaryDirectory(prefix="longmemeval-judge-") as work:
        root = Path(work)
        ref_path = root / "rubrics.json"
        ref_path.write_text(json.dumps(rubrics), encoding="utf-8")
        write_jsonl(build_predictions_path(output_root=root, run_id="blind"), hypotheses)
        result = run_official_evaluation(
            longmemeval_root=evaluator,
            dataset_path=ref_path,
            output_root=root,
            run_id="blind",
            judge_model=judge,
            python_bin=python,
        )
        labels = read_jsonl(result.eval_results_path)
    expected = {row["question_id"] for row in hypotheses}
    grades = {row["question_id"]: row["autoeval_label"]["label"] for row in labels}
    if (
        len(labels) != len(grades)
        or grades.keys() != expected
        or any(type(v) is not bool for v in grades.values())
    ):
        raise ValueError("Judge returned incomplete or invalid grades")
    write_jsonl(
        output,
        (
            {**item, "correct": grades[hyp["question_id"]]}
            for item, hyp in zip(rows, hypotheses, strict=True)
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("review", "dataset", "evaluator", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--judge", default="gpt-4o")
    parser.add_argument(
        "--python", default=sys.executable, help="Interpreter with upstream evaluator dependencies"
    )
    grade_review(**vars(parser.parse_args()))


if __name__ == "__main__":
    main()

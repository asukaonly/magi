"""Check how the paired review enters and leaves the external blind judge."""

import json
from types import SimpleNamespace

import pytest

from benchmark.common.io import read_jsonl, write_jsonl
from benchmark.longmemeval import grade_blind


@pytest.mark.parametrize("missing_grade", [False, True])
def test_judge_receives_no_arm_and_returns_a_grade_for_each_answer(
    tmp_path, monkeypatch, missing_grade
):
    question = "What did the user order?"
    dataset = tmp_path / "dataset.json"
    dataset.write_text(
        json.dumps(
            [
                {
                    "question_id": "original",
                    "question": question,
                    "question_type": "single-session-user",
                    "answer": "tea",
                    "haystack_sessions": [["private to the evaluator"]],
                }
            ]
        )
    )
    review = tmp_path / "review.jsonl"
    rows = [
        {
            "blind_id": key,
            "model_answer": answer,
            "question": question,
            "reference_answer": "tea",
            "correct": None,
        }
        for key, answer in [("opaque-1", "coffee"), ("opaque-2", "tea")]
    ]
    write_jsonl(review, rows)

    def judge(**options):
        predictions = read_jsonl(
            grade_blind.build_predictions_path(
                output_root=options["output_root"],
                run_id=options["run_id"],
            )
        )
        assert predictions == [
            {"question_id": row["blind_id"], "hypothesis": row["model_answer"]} for row in rows
        ]
        rubrics = json.loads(options["dataset_path"].read_text())
        assert [r["question_id"] for r in rubrics] == ["opaque-1", "opaque-2"]
        assert all(
            set(r) == {"question_id", "question_type", "question", "answer"} for r in rubrics
        )
        path = tmp_path / "verdicts.jsonl"
        verdicts = [
            {"question_id": "opaque-2", "autoeval_label": {"label": True}},
            {"question_id": "opaque-1", "autoeval_label": {"label": False}},
        ]
        write_jsonl(path, verdicts[:1] if missing_grade else verdicts)
        return SimpleNamespace(eval_results_path=path)

    monkeypatch.setattr(grade_blind, "run_official_evaluation", judge)
    output = tmp_path / "graded.jsonl"
    kwargs = dict(
        review=review,
        dataset=dataset,
        evaluator=tmp_path,
        output=output,
        judge="gpt-4o",
        python="python",
    )
    if missing_grade:
        with pytest.raises(ValueError, match="incomplete"):
            grade_blind.grade_review(**kwargs)
        assert not output.exists()
    else:
        grade_blind.grade_review(**kwargs)
        assert read_jsonl(output) == [{**rows[0], "correct": False}, {**rows[1], "correct": True}]

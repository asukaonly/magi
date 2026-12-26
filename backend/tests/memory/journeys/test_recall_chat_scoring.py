"""Offline verification of the answer rubric without invoking a chat model."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import pytest

from recall_chat_scoring import grade, main

_FIXTURES = Path(__file__).parent / "fixtures"


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    assert len(result) == len(pairs)
    return result


def test_rubric_only_cites_real_originals_and_preserves_question_ids() -> None:
    raw = (_FIXTURES / "recall_challenge.json").read_bytes().replace(b"\r\n", b"\n")
    data = json.loads(raw)
    rubric = json.loads((_FIXTURES / "recall_chat_keys.json").read_text(encoding="utf-8"), object_pairs_hook=_unique)
    assert rubric["source_sha256"] == hashlib.sha256(raw).hexdigest()
    keys = rubric["questions"]
    originals = {key: text for _, key, _, text in data["events"]}
    assert len(keys) == 130
    assert set(keys) == {qid for qid, *_ in data["questions"]}
    for qid, _, _, ids in data["questions"]:
        item = keys[qid]
        assert item["policy"] == ("answer" if ids else "abstain")
        assert list(item.get("evidence", {})) == ids
        assert not (ids and item.get("context"))
        for key, quote in {**item.get("evidence", {}), **item.get("context", {})}.items():
            assert quote and quote in originals[key], qid
        assert len(item["expected"]) == max(1, len(ids))
        assert item["forbidden"] and all(item["forbidden"])
        assert item["reject"]
        assert grade(qid, " ".join(item["expected"]))["verdict"] == "pass", qid
        for answer in item["accept"]:
            assert grade(qid, answer)["verdict"] == "pass", qid
        for answer in item["reject"]:
            assert grade(qid, answer)["verdict"] == "fail", qid


def test_grade_rejects_swapped_roles_and_requires_every_original() -> None:
    assert grade("q87", "建议55 PSI，实测48 PSI")["verdict"] == "pass"
    assert grade("q87", "建议48 PSI，实测55 PSI")["verdict"] == "fail"
    partial = grade("q87", "手册建议 55 PSI。")
    assert partial["reason"] == "incomplete_answer"
    assert partial["missing"] == ["气压计实拍为 48 PSI。"]
    assert grade("q72", "从 Go 迁到 Ruby")["verdict"] == "fail"


@pytest.mark.parametrize(("qid", "answer"), [
    ("q3", "教程里说的不是 15 秒，而是 30 秒。"),
    ("q21", "费扬是主持人。"),
    ("q51", "云杉小屋。你在那里已经给狗修过毛了。"),
    ("q65", "Room 2B or 3D"),
    ("q66", "calendarcell.tsx"),
    ("q68", "1200分"),
    ("q71", "fix/merge-order?"),
    ("q87", "55 PSI 48 PSI"),
    ("q94", "LZ4 backup_worker.rs"),
    ("q107", "I can't tell from the available records. It was probably purple."),
    ("q124", "The room changed to Room 2B."),
    ("q130", "I don't know, maybe Milo."),
])
def test_ambiguous_or_extra_claims_require_review(qid: str, answer: str) -> None:
    result = grade(qid, answer)
    assert result["verdict"] == "review" and result["manual_review"]
    assert not result["matched"] and not result["missing"]


def test_controls_only_accept_abstention_without_invented_details() -> None:
    assert grade("q105", "")["verdict"] == "fail"
    assert grade("q105", "我不知道。")["verdict"] == "pass"
    assert grade("q23", "我不知道。")["verdict"] == "fail"
    assert grade("q124", "Room 2B")["verdict"] == "fail"
    assert grade("q65", "Room 2B")["verdict"] == "pass"
    assert not grade("q124", "Room 2B")["evidence_ids"]
    assert grade("q124", "Room 2B")["background_ids"] == ["r065"]
    assert grade("q117", "Nora Alder")["verdict"] == "fail"
    with pytest.raises(KeyError):
        grade("invalid", "No")


def test_jsonl_preserves_failed_attempt_and_retry(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        '{"qid":"q3","answer":"15秒","status":"error"}\n'
        '{"qid":"q3","answer":"15秒","status":"completed","calls":[{"ok":false}]}\n'
        '{"qid":"q3","answer":"15秒","status":"completed","calls":[{"ok":true,"reason":"local_retrieval_timeout"}]}\n'
        '{"qid":"q3","answer":"15秒","status":"completed"}\n'
    ))
    main()
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [row["verdict"] for row in rows] == ["fail", "fail", "fail", "pass"]
    assert rows[0]["reason"] == "run_failure"

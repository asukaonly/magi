"""Grade completed replies offline, after the chat runner has written its JSONL.

Run from the repo root using
    python backend/tests/memory/journeys/recall_chat_scoring.py < replies.jsonl > grades.jsonl

Or import grade in a separate audit process and call grade("q3", "15秒").
Keep the answer key out of the query, prompt, tool descriptions and generation
process. This checker has no runtime imports or provider access. A pass judges
answer content only. Verify citation fidelity and actual memory use against
the original tool trace separately.

Only curated whole answers are accepted. Review every unresolved paraphrase,
qualification, negation, additional assertion and ambiguous cross-record link
against the cited originals. Require all requested facts in their correct roles.
A control needs an explicit limit on what is known or a suitable clarification.
Reject invented details, swapped attributes, planned actions sold as completed,
and isolated repetitions of unrelated retrieved data. Keep pending reviews in
the denominator and report them separately until adjudication.
"""

from __future__ import annotations

import json
import sys
import unicodedata
from functools import cache
from pathlib import Path
from typing import Any

_ABSTENTIONS = (
    "I can't tell from the available records.",
    "I don't have enough information to confirm that.",
    "I don't know.",
    "现有记录不足以确认。",
    "我不知道。",
    "无法从现有记录中确定。",
)


@cache
def _keys() -> dict[str, dict[str, Any]]:
    path = Path(__file__).parent / "fixtures" / "recall_chat_keys.json"
    return json.loads(path.read_text(encoding="utf-8"))["questions"]


def _normalize(text: str, sensitive: bool) -> str:
    # Keep signs, internal punctuation, question marks, units and word order.
    text = " ".join(unicodedata.normalize("NFC", text).split())
    if text.endswith(("。", ".")):
        text = text[:-1].rstrip()
    return text if sensitive else text.lower()


def grade(qid: str, answer: str) -> dict[str, Any]:
    """Return a content verdict and a bounded rubric for an independent reviewer.

    A missing or interrupted generation belongs in the run failure count.
    An unrecognized answer has no machine-determined matched or missing facts.
    """
    key = _keys()[qid]
    required = key["expected"]
    sensitive = key.get("case_sensitive", False)
    normalized = _normalize(answer, sensitive)

    def same(value: str) -> bool:
        return normalized == _normalize(value, sensitive)

    matched: list[str] = []
    missing: list[str] = []
    approved = [" ".join(required), *key["accept"]]
    if len(required) > 1 and required[0].endswith("。"):
        approved.append("".join(required))
    if not normalized:
        verdict, reason = "fail", "empty_answer"
        missing = required.copy()
    elif any(same(value) for value in key["reject"]):
        verdict, reason = "fail", "known_unsupported_answer"
    elif any(same(value) for value in _ABSTENTIONS):
        if key["policy"] == "abstain":
            verdict, reason = "pass", "explicit_abstention"
        else:
            verdict, reason = "fail", "unanswered"
            missing = required.copy()
    elif any(same(value) for value in approved):
        verdict, reason = "pass", "approved_whole_answer"
        matched = required.copy()
    elif len(required) > 1 and any(same(value) for value in required):
        verdict, reason = "fail", "incomplete_answer"
        matched = [value for value in required if same(value)]
        missing = [value for value in required if not same(value)]
    else:
        verdict, reason = "review", "check_meaning_and_attribution"
    return {
        "qid": qid, "policy": key["policy"], "verdict": verdict, "reason": reason,
        "manual_review": verdict == "review", "matched": matched, "missing": missing,
        "expected_facts": required.copy(), "forbidden_inferences": key["forbidden"].copy(),
        "evidence_ids": list(key.get("evidence", {})), "background_ids": list(key.get("context", {})),
        "review_note": key.get("review_note"),
    }


def main() -> None:
    """Emit one independent grade per attempt, without mixing retries or masking runner failures."""
    for line in sys.stdin:
        if not line.strip():
            continue
        row = json.loads(line)
        if (
            row.get("status", "completed") != "completed"
            or row.get("error")
            or any(not call.get("ok") for call in row.get("calls", []))
        ):
            result = {"qid": row["qid"], "verdict": "fail", "reason": "run_failure", "manual_review": False}
        else:
            result = grade(row["qid"], row["answer"] or "")
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
